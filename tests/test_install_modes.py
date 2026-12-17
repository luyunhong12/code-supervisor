"""安装分组只调度所选工具链，验证时不联网或安装软件。"""

import os
from pathlib import Path
import shutil
import subprocess
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("mode", ["python", "cpp", "java", "all"])
def test_bootstrap_language_dispatch(tmp_path, mode):
    """用记录参数的可执行文件验证安装分支，不执行真实 pip/npm。

    Args:
        tmp_path: pytest 提供的独立脚本与工具目录。
        mode: 选择的安装模式。
    """
    project = tmp_path / "project"
    (project / "scripts").mkdir(parents=True)
    (project / "tools").mkdir()
    shutil.copy2(ROOT / "scripts/bootstrap.sh", project / "scripts/bootstrap.sh")
    for name in ("package.json", "package-lock.json"):
        (project / "tools" / name).write_text("{}")
    binaries = tmp_path / "bin"
    binaries.mkdir()
    log = tmp_path / "calls"
    recorder = '#!/bin/sh\nprintf "%s\\n" "$*" >> "$INSTALL_TEST_LOG"\n'
    for name in ("python3", "npm", "node", "javac", "mvn"):
        path = binaries / name
        path.write_text(recorder)
        path.chmod(0o755)
    # 模拟 venv 已就绪，让 Python stub 只记录 pip/解析器调用。
    (project / ".venv/bin").mkdir(parents=True)
    for name in ("python", "supervisor"):
        path = project / ".venv/bin" / name
        path.write_text(recorder)
        path.chmod(0o755)
    env = dict(
        os.environ,
        PATH=str(binaries) + os.pathsep + os.environ["PATH"],
        INSTALL_TEST_LOG=str(log),
    )
    done = subprocess.run(
        ["bash", str(project / "scripts/bootstrap.sh"), mode],
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    calls = log.read_text()
    assert f"doctor --language {mode}" in calls
    if mode == "java":
        assert "-version" in calls
        assert (
            "ci --" not in calls
            and "pip install -c requirements-lock.txt -e ." in calls
        )
        return
    assert ("ci --prefix .tools" in calls) == (mode != "python")
    assert ("requirements-ub.txt" in calls) == (mode != "cpp")
    assert f".[{'quality' if mode == 'all' else mode}]" in calls


def test_bootstrap_rejects_invalid_mode(tmp_path):
    """无效模式在创建环境或安装前返回错误。

    Args:
        tmp_path: pytest 提供的独立脚本目录。
    """
    (tmp_path / "scripts").mkdir()
    shutil.copy2(ROOT / "scripts/bootstrap.sh", tmp_path / "scripts/bootstrap.sh")
    done = subprocess.run(
        ["bash", str(tmp_path / "scripts/bootstrap.sh"), "unknown"],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 2
    assert not (tmp_path / ".venv").exists()


def test_optional_dependencies_cover_both_languages():
    """兼容的完整安装组包含两种语言组的全部直接依赖。"""
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    groups = config["project"]["optional-dependencies"]
    assert set(groups["python"]) | set(groups["cpp"]) <= set(groups["quality"])
    assert "PyYAML==6.0.3" in config["project"]["dependencies"]


def test_bad_runtime_hash(tmp_path):
    """离线安装包校验失败时不能解压或启用。

    Args:
        tmp_path: 独立安装目录。
    """
    (tmp_path / "scripts").mkdir()
    script = tmp_path / "scripts/install_runtimes.sh"
    shutil.copy2(ROOT / "scripts/install_runtimes.sh", script)
    archive = tmp_path / "bad.tar.gz"
    archive.write_bytes(b"broken")
    done = subprocess.run(
        ["bash", str(script), "maven"],
        env=dict(os.environ, SUPERVISOR_MAVEN_ARCHIVE=str(archive)),
        capture_output=True,
    )
    assert done.returncode != 0
    assert not list((tmp_path / ".tools/runtimes").iterdir())


def test_runtime_path(tmp_path, monkeypatch):
    """命令退出后不污染调用进程的环境。

    Args:
        tmp_path: 模拟工具目录。
        monkeypatch: 设置工具路径。
    """
    from code_supervisor import cli

    binary = tmp_path / ".tools/runtimes/maven-3.9.9/bin"
    binary.mkdir(parents=True)
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "src/code_supervisor/cli.py"))
    monkeypatch.setenv("PATH", "original")

    def probe():
        """确认临时搜索顺序。"""
        assert os.environ["PATH"].split(os.pathsep) == [str(binary), "original"]
        return 0

    monkeypatch.setattr(cli, "dispatch", probe)
    assert cli.main() == 0
    assert os.environ["PATH"] == "original"


def test_pin_scanner(tmp_path):
    """固定扫描版本后，开发代码变更或报告失效不能影响已有入口。

    Args:
        tmp_path: 独立的模拟安装和开发目录。
    """
    import hashlib
    import json
    import sys

    dev = tmp_path / "dev"
    base = tmp_path / "scan"
    for folder in ["node_modules", ".tools", ".venv/bin"]:
        (base / folder).mkdir(parents=True)
    (base / ".venv/bin/python").symlink_to(sys.executable)
    (dev / "scripts").mkdir(parents=True)
    script = dev / "scripts/pin_scanner.sh"
    shutil.copy(ROOT / "scripts/pin_scanner.sh", script)
    src = dev / "src/code_supervisor"
    src.mkdir(parents=True)
    (src / "__init__.py").touch()
    code = src / "cli.py"
    code.write_text("def main(): print('original')")
    config = dev / "supervisor.toml"
    config.write_text("version=1")
    report = tmp_path / "report.json"
    data = dict(
        root=str(dev),
        config=str(config),
        config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(),
        profile="full",
        exit_code=0,
        source_unchanged=True,
        results=[dict(id="tests", status="pass", tests=1)],
        hashes={
            str(f.relative_to(dev)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in src.iterdir()
        },
        rule_set_version="v1",
    )
    report.write_text(json.dumps(data))
    argv = ["bash", str(script), str(base), str(report)]
    subprocess.run(argv, check=True)
    storage = base / ".generated/scanners"
    current = (storage / "current").resolve()
    code.write_text("def main(): print('changed')")
    assert subprocess.run(argv).returncode != 0
    assert (storage / "current").resolve() == current
    assert (
        subprocess.check_output(
            [storage / "supervisor-stable"], cwd=dev, text=True
        ).strip()
        == "original"
    )
    assert subprocess.run(["bash", str(script), str(dev), str(report)]).returncode != 0
