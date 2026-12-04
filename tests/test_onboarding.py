"""前端初始化必须识别框架，并保持未配置质量门禁显式失败。"""

import json
import tomllib

import pytest

from code_supervisor import onboarding
from code_supervisor.config import load


@pytest.mark.parametrize("language", ["javascript", "vue", "react"])
def test_frontend_template(tmp_path, language):
    """模板能够被正式配置加载器解析，并保留覆盖率和变异必需项。

    Args:
        tmp_path: 临时工程。
        language: 前端框架。
    """
    deps = {} if language == "javascript" else {language: "1"}
    (tmp_path / "package.json").write_text(
        json.dumps(dict(dependencies=deps, scripts=dict(test="vitest run")))
    )
    assert onboarding.detect_language(tmp_path) == language
    path = tmp_path / "supervisor.toml"
    path.write_text(onboarding.frontend_template(tmp_path, language))
    cfg = load(tmp_path, path)
    assert "js-coverage" in cfg["required"]["full"]
    assert "js-mutation" in cfg["required"]["deep"]
    assert cfg["commands"][0]["argv"] == ["npm", "test"]
    assert tomllib.loads(path.read_text())["checks"]


def test_install_requires_explicit_opt_in(tmp_path, monkeypatch, capsys):
    """默认仅打印计划，禁止隐式 npm 安装。

    Args:
        tmp_path: 临时工程。
        monkeypatch: 替换执行器。
        capsys: 捕获计划文本。
    """
    (tmp_path / "package.json").write_text("{}")

    def forbidden(*args, **kwargs):
        """拒绝默认路径发生进程调用。

        Args:
            args: 位置参数。
            kwargs: 命名参数。
        """
        raise AssertionError("unexpected installation")

    monkeypatch.setattr(onboarding.subprocess, "run", forbidden)
    assert onboarding.setup_frontend(tmp_path, "vue") == 0
    plan = json.loads(capsys.readouterr().out)
    assert "--ignore-scripts" in plan["command"]
    assert any(value.startswith("vue-tsc@") for value in plan["command"])


def test_doctor_missing_dependencies_fails(tmp_path, capsys):
    """空工程不能在前端环境检查中通过。

    Args:
        tmp_path: 临时工程。
        capsys: 捕获 JSON。
    """
    assert onboarding.frontend_doctor(tmp_path, "javascript") == 2
    assert any(not row["available"] for row in json.loads(capsys.readouterr().out))


def test_toolchain_detects_lock_change(tmp_path):
    """锁文件变化会改变比较使用的工具链身份。

    Args:
        tmp_path: 临时工程。
    """
    path = tmp_path / "package-lock.json"
    path.write_text("{}")
    before = onboarding.toolchain_identity(tmp_path)
    path.write_text('{"changed":true}')
    assert onboarding.toolchain_identity(tmp_path) != before


@pytest.mark.parametrize("language", ["javascript", "vue", "react"])
def test_scaffold_preserves_existing_config(tmp_path, language):
    """生成框架专属配置，再次运行不能覆盖使用者修改。

    Args:
        tmp_path: 工程目录。
        language: 框架名称。
    """
    onboarding.scaffold_frontend(tmp_path, language)
    path = tmp_path / "eslint.config.mjs"
    original = path.read_text()
    assert "no-eval" in original
    if language != "javascript":
        assert "eslint-plugin-" + language in original
    path.write_text("user configuration")
    onboarding.scaffold_frontend(tmp_path, language)
    assert path.read_text() == "user configuration"
    assert json.loads((tmp_path / "tsconfig.json").read_text())["compilerOptions"][
        "checkJs"
    ]


@pytest.mark.parametrize("returncode,expected", [(0, 0), (1, 2)])
def test_explicit_install_command(tmp_path, monkeypatch, capsys, returncode, expected):
    """显式安装传递固定依赖、安全开关和超时，失败不能返回成功。

    Args:
        tmp_path: 临时工程。
        monkeypatch: 替换进程调用。
        capsys: 捕获计划。
        returncode: npm 返回码。
        expected: 工具预期返回码。
    """
    from types import SimpleNamespace

    (tmp_path / "package.json").write_text("{}")
    calls = []

    def run(command, **kwargs):
        """记录安装进程调用。

        Args:
            command: 安装参数。
            kwargs: 执行限制。
        """
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=returncode)

    monkeypatch.setattr(onboarding.subprocess, "run", run)
    assert onboarding.setup_frontend(tmp_path, "react", True) == expected
    plan = json.loads(capsys.readouterr().out)
    assert plan["install"] is True
    assert calls == [(plan["command"], dict(cwd=tmp_path, check=False, timeout=600))]
    assert "eslint-plugin-react@7.37.5" in plan["command"]


@pytest.mark.parametrize(
    "version,available",
    [
        ("v20.19.0", False),
        ("v22.22.1", False),
        ("v22.22.2", True),
        ("v22.23.0", True),
        ("v23.0.0", False),
        ("v24.14.9", False),
        ("v24.15.0", True),
        ("v24.18.0", True),
        ("v25.0.0", True),
        ("broken", False),
    ],
)
def test_doctor_node_version_boundary(
    tmp_path, monkeypatch, capsys, version, available
):
    """在全部依赖齐备时，验证 Node 支持边界而不是被缺包结果掩盖。

    Args:
        tmp_path: 工程目录。
        monkeypatch: 假工具接口。
        capsys: 诊断输出。
        version: Node 版本字符串。
        available: 是否支持。
    """
    from types import SimpleNamespace

    for name, pinned in onboarding.packages("javascript").items():
        path = tmp_path / "node_modules" / name / "package.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(name=name, version=pinned)))

    def which(name):
        """定位固定工具路径。

        Args:
            name: 工具名。
        """
        return "/fake/" + name

    def run(argv, **kwargs):
        """返回 Node 或 npm 版本，不执行宿主工具。

        Args:
            argv: 工具参数。
            kwargs: 运行限制。
        """
        assert kwargs == dict(capture_output=True, text=True, timeout=10)
        assert argv[1] == "--version"
        return SimpleNamespace(
            returncode=0, stdout=version if argv[0].endswith("node") else "11.0.0"
        )

    monkeypatch.setattr(onboarding.shutil, "which", which)
    monkeypatch.setattr(onboarding.subprocess, "run", run)
    assert onboarding.frontend_doctor(tmp_path, "javascript") == (0 if available else 2)
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["available"] is available
    assert rows[1]["available"] is True
    assert all(row["available"] and row["tested_version"] for row in rows[2:])


def test_package_plan_framework_membership():
    """四类安装计划各自包含必要工具，不能混入业务运行时。"""
    js = onboarding.packages("javascript")
    vue = onboarding.packages("vue")
    react = onboarding.packages("react")
    all_tools = onboarding.packages("frontend")
    assert set(js) < set(vue) and set(js) < set(react)
    assert set(all_tools) == set(vue) | set(react)
    assert "vue-tsc" not in react and "eslint-plugin-react" not in vue
    assert not {"vue", "react", "react-dom"} & set(all_tools)


def test_empty_project_defaults_and_missing_manifest(tmp_path):
    """无清单使用兼容模板，安装请求则明确拒绝。

    Args:
        tmp_path: 空目录。
    """
    assert onboarding.detect_language(tmp_path) == "all"
    with pytest.raises(ValueError, match="package.json"):
        onboarding.setup_frontend(tmp_path, "javascript", True)
    assert "尚未" not in onboarding.frontend_template(tmp_path, "javascript")
    assert "未发现 npm test" in onboarding.frontend_template(tmp_path, "javascript")


@pytest.mark.parametrize("failure", ["missing", "nonzero", "timeout", "oserror"])
def test_doctor_executable_failures(tmp_path, monkeypatch, capsys, failure):
    """不可执行工具不能被仅有路径的诊断当作可用。

    Args:
        tmp_path: 工程目录。
        monkeypatch: 替换进程 API。
        capsys: 捕获结果。
        failure: 失败模式。
    """
    from types import SimpleNamespace

    def which(name):
        """返回路径或显式缺失。

        Args:
            name: 工具名。
        """
        return None if failure == "missing" else name

    def run(argv, **kwargs):
        """制造环境故障。

        Args:
            argv: 进程参数。
            kwargs: 执行设置。
        """
        if failure == "timeout":
            raise onboarding.subprocess.TimeoutExpired(argv, 10)
        if failure == "oserror":
            raise OSError("无法执行")
        return SimpleNamespace(returncode=1, stdout="v24.18.0")

    monkeypatch.setattr(onboarding.shutil, "which", which)
    monkeypatch.setattr(onboarding.subprocess, "run", run)
    assert onboarding.frontend_doctor(tmp_path, "javascript") == 2
    assert all(not row["available"] for row in json.loads(capsys.readouterr().out)[:2])


def test_typescript_detection_and_templates(tmp_path):
    """有类型源码才推断 TypeScript，模板的 JSX 范围保持合法。

    Args:
        tmp_path: 独立前端工程。
    """
    from code_supervisor.onboarding import detect_language, scaffold_frontend

    (tmp_path / "package.json").write_text('{"devDependencies":{"typescript":"5.9.3"}}')
    (tmp_path / "src").mkdir()
    (tmp_path / "src/a.js").write_text("export const a=1;")
    assert detect_language(tmp_path) == "javascript"
    (tmp_path / "src/a.ts").write_text("export const b: number=1;")
    assert detect_language(tmp_path) == "typescript"
    scaffold_frontend(tmp_path, "typescript")
    config = json.loads((tmp_path / "tsconfig.json").read_text())
    assert "**/*.jsx" in config["include"]
    assert "**/*.tsx" in config["include"]
    assert "@typescript-eslint/parser" in (tmp_path / "eslint.config.mjs").read_text()
