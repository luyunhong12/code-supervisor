"""前端初始化、安装和诊断的集成测试。"""

import json
from types import SimpleNamespace

import pytest

from code_supervisor import cli, onboarding


@pytest.mark.parametrize("language,plugin", [("auto", "vue"), ("react", "react")])
def test_cli_framework_detection_and_override(tmp_path, monkeypatch, language, plugin):
    """CLI 自动识别框架并尊重显式覆盖选择。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
        language: 用于本项边界验证的输入参数。
        plugin: 用于本项边界验证的输入参数。
    """
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"vue": "3"}}))
    monkeypatch.setattr(
        "sys.argv", ["supervisor", "init", str(tmp_path), "--language", language]
    )
    assert cli.main() == 0
    assert "eslint-plugin-" + plugin in (tmp_path / "eslint.config.mjs").read_text()
    assert "frontend-docs" in (tmp_path / "supervisor.toml").read_text()


def test_unicode_install_and_doctor_output(tmp_path, capsys):
    """终端计划和环境诊断应直接呈现中文工程名与错误路径。

    Args:
        tmp_path: 独立工程目录。
        capsys: 捕获终端输出。
    """
    project = tmp_path / "中文工程"
    project.mkdir()
    (project / "package.json").write_text("{}")
    onboarding.setup_frontend(project, "javascript")
    assert "中文工程" in capsys.readouterr().out
    onboarding.frontend_doctor(project, "javascript")
    assert "中文工程" in capsys.readouterr().out


@pytest.mark.parametrize(
    "metadata", [{"name": "not-eslint", "version": "9"}, {"name": "eslint"}]
)
def test_doctor_does_not_trust_mismatched_package(tmp_path, capsys, metadata):
    """有文件但身份或版本不完整的包不能视为安装就绪。

    Args:
        tmp_path: 独立工程目录。
        capsys: 捕获终端输出。
        metadata: 本地包清单的内容。
    """
    p = tmp_path / "node_modules/eslint/package.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(metadata))
    onboarding.frontend_doctor(tmp_path, "javascript")
    row = next(r for r in json.loads(capsys.readouterr().out) if r["tool"] == "eslint")
    assert row["available"] is False


def test_install_security_overrides_preserve_project(tmp_path, monkeypatch, capsys):
    """安全修复计划可审查，安装保留原项目字段和不冲突的覆盖规则。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
        capsys: 捕获终端输出。
    """
    manifest = tmp_path / "package.json"
    manifest.write_text(json.dumps(dict(name="中文工程", overrides={"other": "1.0.0"})))
    original = manifest.read_bytes()
    assert onboarding.setup_frontend(tmp_path, "javascript") == 0
    assert manifest.read_bytes() == original
    plan = json.loads(capsys.readouterr().out)
    assert plan["overrides"]["minimatch@>=7 <11.0.8"] == "11.0.10"

    def run(command, **kwargs):
        """安装开始前修复策略必须已写入 npm 清单。

        Args:
            command: 用于本项边界验证的输入参数。
            kwargs: 额外的工具执行参数。
        """
        data = json.loads(manifest.read_text())
        assert data["overrides"]["other"] == "1.0.0"
        assert data["overrides"]["glob@>=9 <14.0.6"] == "14.0.6"
        assert "中文工程" in manifest.read_text()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(onboarding.subprocess, "run", run)
    assert onboarding.setup_frontend(tmp_path, "javascript", True) == 0


@pytest.mark.parametrize("overrides", [[], {"glob@>=9 <14.0.6": "13.0.0"}])
def test_install_refuses_conflicting_override(tmp_path, overrides):
    """已有安全覆盖规则不被静默改写。

    Args:
        tmp_path: 独立工程目录。
        overrides: 用户原有的 npm 覆盖规则。
    """
    path = tmp_path / "package.json"
    path.write_text(json.dumps(dict(overrides=overrides)))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        onboarding.setup_frontend(tmp_path, "javascript", True)
    assert path.read_bytes() == before
