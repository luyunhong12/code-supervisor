"""提交门禁针对真实 Git 索引的隔离、失败传播和竞态验证。"""

from pathlib import Path
import os
import runpy
import shlex
import sys
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def gate():
    """加载门禁脚本而不执行命令入口。"""
    return runpy.run_path(str(ROOT / "scripts/check_staged.py"))


@pytest.fixture
def repo(tmp_path, gate):
    """建立未提交的新仓库并暂存文件。

    Args:
        tmp_path: 临时目录。
        gate: 门禁函数映射。
    """
    root = tmp_path / "repo"
    root.mkdir()
    git = gate["git"]
    git(root, "init", "--quiet")
    git(root, "config", "user.name", "Gate Test")
    git(root, "config", "user.email", "gate@example.invalid")
    (root / "source.py").write_text('"""暂存代码。"""\n')
    git(root, "add", ".")
    return root


def test_export_uses_index_not_worktree(repo, gate, tmp_path):
    """部分暂存、新增和删除以索引为准，未跟踪文件不进入快照。

    Args:
        repo: 临时仓库。
        gate: 门禁函数映射。
        tmp_path: 临时目录。
    """
    git = gate["git"]
    (repo / "deleted.py").write_text("old")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "baseline")
    git(repo, "rm", "deleted.py")
    (repo / "deleted.py").write_text("unstaged recreation")
    (repo / "source.py").write_text("unstaged fix")
    (repo / "untracked.py").write_text("must not appear")
    tree = git(repo, "write-tree")
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    gate["export_index"](repo, snapshot, tree)
    assert (snapshot / "source.py").read_text() == '"""暂存代码。"""\n'
    assert not (snapshot / "deleted.py").exists()
    assert not (snapshot / "untracked.py").exists()
    assert (repo / "source.py").read_text() == "unstaged fix"
    assert git(repo, "write-tree") == tree


@pytest.mark.parametrize("status", [0, 1, 2])
def test_main_propagates_status(repo, gate, monkeypatch, status):
    """门禁不吞掉检查失败或工具错误，首次提交也能检查。

    Args:
        repo: 临时仓库。
        gate: 门禁函数映射。
        monkeypatch: 替换执行器。
        status: 模拟检查退出码。
    """

    def result(*args):
        """返回模拟检查结果。

        Args:
            args: 门禁执行器参数。
        """
        return status

    monkeypatch.chdir(repo)
    monkeypatch.setitem(gate["main"].__globals__, "check_snapshot", result)
    assert gate["main"]() == status
    metadata = list((repo / ".generated/commit-gate").glob("*/index.json"))
    assert len(metadata) == 1


def test_index_changes_are_rejected(repo, gate, monkeypatch):
    """即使检查通过，执行期间暂存区变化也必须拒绝提交。

    Args:
        repo: 临时仓库。
        gate: 门禁函数映射。
        monkeypatch: 替换执行器。
    """

    def change_index(*args):
        """模拟检查过程中另一进程暂存源码。

        Args:
            args: 门禁执行器参数。
        """
        (repo / "source.py").write_text("changed")
        gate["git"](repo, "add", ".")
        return 0

    monkeypatch.chdir(repo)
    monkeypatch.setitem(gate["main"].__globals__, "check_snapshot", change_index)
    assert gate["main"]() == 2


def test_external_symlink_rejected(repo, gate, tmp_path):
    """外部符号链接不能把工作区内容带入提交快照。

    Args:
        repo: 临时仓库。
        gate: 门禁函数映射。
        tmp_path: 临时目录。
    """
    (repo / "external").symlink_to(tmp_path)
    gate["git"](repo, "add", ".")
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    with pytest.raises(ValueError, match="符号链接"):
        gate["export_index"](repo, snapshot, gate["git"](repo, "write-tree"))


@pytest.mark.parametrize("status", [0, 1, 2])
def test_git_commit_blocks_nonzero_hook(repo, status):
    """真实提交在钩子非零退出时不创建提交。

    Args:
        repo: 临时仓库。
        status: 钩子返回的门禁状态。
    """
    hook = repo / ".git/hooks/pre-commit"
    hook.write_text(f"#!/bin/sh\nexit {status}\n")
    hook.chmod(0o755)
    done = subprocess.run(
        ["git", "-C", str(repo), "commit", "-qm", "test"], check=False
    )
    assert (done.returncode == 0) == (status == 0)
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "HEAD"],
        capture_output=True,
        check=False,
    )
    assert (head.returncode == 0) == (status == 0)


def test_snapshot_environment_drops_original_index(gate, monkeypatch):
    """副本中的测试不能通过继承环境误操作原暂存区。

    Args:
        gate: 门禁函数映射。
        monkeypatch: 环境变量替换器。
    """
    monkeypatch.setenv("GIT_INDEX_FILE", "/original/index")
    monkeypatch.setenv("GIT_DIR", "/original/git")
    monkeypatch.setenv("PYTHONPATH", "/original/src")
    env = gate["clean_environment"]()
    assert not {"GIT_INDEX_FILE", "GIT_DIR", "PYTHONPATH"} & env.keys()


@pytest.mark.parametrize("valid", [False, True])
def test_real_commit_checks_staged_rules(repo, valid):
    """真实 Git 钩子使用文档规则检查暂存内容，未暂存修改不能改变结论。

    Args:
        repo: 临时仓库。
        valid: 暂存版本是否符合文档规则。
    """
    good, bad = '"""中文模块。"""\n', "value = 1\n"
    source = repo / "source.py"
    source.write_text(good if valid else bad)
    subprocess.run(["git", "-C", str(repo), "add", "source.py"], check=True)
    source.write_text(bad if valid else good)
    code = (
        "import runpy, sys; "
        "from code_supervisor.checks import python_docs; "
        f"m=runpy.run_path({str(ROOT / 'scripts/check_staged.py')!r}); "
        "m['main'].__globals__['check_snapshot'] = "
        "lambda root,snapshot,output: int(python_docs(snapshot,['source.py'])['status'] != 'pass'); "
        "sys.exit(m['main']())"
    )
    hook = repo / ".git/hooks/pre-commit"
    hook.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c {shlex.quote(code)}\n"
    )
    hook.chmod(0o755)
    done = subprocess.run(
        ["git", "-C", str(repo), "commit", "-qm", "rules"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode == 0) == valid, done.stdout + done.stderr
    assert source.read_text() == (bad if valid else good)


def test_export_nested_executable_and_internal_link(repo, gate, tmp_path):
    """导出嵌套文件、可执行位和内部链接，保持原始字节。

    Args:
        repo: 临时仓库。
        gate: 门禁函数映射。
        tmp_path: 临时目录。
    """
    source = repo / "nested/deeper/tool"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"#!/bin/sh\r\nexit 0\r\n")
    source.chmod(0o755)
    (repo / "link").symlink_to("source.py")
    gate["git"](repo, "add", ".")
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    gate["export_index"](repo, snapshot, gate["git"](repo, "write-tree"))
    copied = snapshot / "nested/deeper/tool"
    assert copied.read_bytes() == source.read_bytes()
    assert copied.stat().st_mode & 0o777 == 0o755
    assert (snapshot / "source.py").stat().st_mode & 0o777 == 0o644
    assert (snapshot / "link").is_symlink()
    assert (snapshot / "link").read_bytes() == (snapshot / "source.py").read_bytes()


@pytest.mark.parametrize("actual", ["1", "2"])
def test_version_pin_is_enforced(tmp_path, gate, monkeypatch, actual):
    """工具版本与暂存配置不一致时拒绝放行，其他依赖不误判。

    Args:
        tmp_path: 项目目录。
        gate: 门禁函数映射。
        monkeypatch: 依赖元数据替换器。
        actual: 模拟的已安装工具版本。
    """
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies=["black==1", "other==3", "unpinned"]\n'
        '[project.optional-dependencies]\ndev=["mypy==1"]\n'
    )
    calls = []

    def version(name):
        """仅查询应该检查的工具版本。

        Args:
            name: 依赖名称。
        """
        calls.append(name)
        return actual

    monkeypatch.setattr("importlib.metadata.version", version)
    if actual == "1":
        gate["verify_versions"](tmp_path)
        assert calls == ["black", "mypy"]
    else:
        with pytest.raises(ValueError, match="black 需要"):
            gate["verify_versions"](tmp_path)


@pytest.mark.parametrize("outcomes", [(0, 0), (1,), (2,), (0, 1)])
def test_snapshot_commands_propagate_failures(
    repo, gate, tmp_path, monkeypatch, outcomes
):
    """检查器及类型检查失败不可吞掉，命令在隔离快照执行。

    Args:
        repo: 原仓库。
        gate: 门禁函数映射。
        tmp_path: 临时目录。
        monkeypatch: 执行器替换器。
        outcomes: 模拟的检查结果顺序。
    """
    from types import SimpleNamespace

    (repo / "pyproject.toml").write_text(
        "[project]\ndependencies=[]\n[project.optional-dependencies]\ndev=[]\n"
    )
    gate["git"](repo, "add", ".")
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    gate["export_index"](repo, snapshot, gate["git"](repo, "write-tree"))
    for name in (
        ".venv",
        ".tools",
        "node_modules",
        "examples/frontend-demo/node_modules",
    ):
        (repo / name).mkdir(parents=True)
    output = tmp_path / "reports"
    calls = []

    def run(command, cwd, env, check):
        """模拟检查器返回值并验证执行边界。

        Args:
            command: 待执行命令。
            cwd: 子进程目录。
            env: 隔离环境。
            check: 子进程错误处理开关。
        """
        assert cwd == snapshot and check is False
        assert env["PYTHONPATH"] == str(snapshot / "src")
        assert env["PYTHONDONTWRITEBYTECODE"] == "1"
        assert not any(key.startswith("GIT_") for key in env)
        calls.append(command)
        return SimpleNamespace(returncode=outcomes[len(calls) - 1])

    monkeypatch.setitem(
        gate["check_snapshot"].__globals__,
        "subprocess",
        SimpleNamespace(run=run, check_output=subprocess.check_output),
    )
    assert gate["check_snapshot"](repo, snapshot, output) == outcomes[-1]
    assert len(calls) == len(outcomes)
    assert calls[0][1:5] == ["-m", "code_supervisor.cli", "check", str(snapshot)]
    assert calls[0][5:] == [
        "--profile",
        "full",
        "--run-commands",
        "--output",
        str(output),
    ]
    if len(calls) == 2:
        assert calls[1][1:4] == ["-m", "mypy", "src/code_supervisor"]
        assert calls[1][-2:] == ["--cache-dir", os.devnull]
    assert (
        snapshot / "examples/frontend-demo/node_modules"
    ).resolve() == repo / "examples/frontend-demo/node_modules"


@pytest.mark.parametrize("stage", [False, True])
def test_snapshot_mutation_is_rejected(repo, gate, tmp_path, monkeypatch, stage):
    """检查命令改写源码或索引，即使返回成功也不能放行。

    Args:
        repo: 原仓库。
        gate: 门禁函数映射。
        tmp_path: 临时目录。
        monkeypatch: 执行器替换器。
        stage: 是否同时暂存修改。
    """
    from types import SimpleNamespace

    (repo / "pyproject.toml").write_text(
        "[project]\ndependencies=[]\n[project.optional-dependencies]\ndev=[]\n"
    )
    gate["git"](repo, "add", ".")
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    gate["export_index"](repo, snapshot, gate["git"](repo, "write-tree"))

    def run(*args, **kwargs):
        """模拟工具改写快照。

        Args:
            args: 执行参数。
            kwargs: 子进程选项。
        """
        (snapshot / "source.py").write_text("changed")
        if stage:
            gate["git"](snapshot, "add", ".")
        return SimpleNamespace(returncode=0)

    monkeypatch.setitem(
        gate["check_snapshot"].__globals__,
        "subprocess",
        SimpleNamespace(run=run, check_output=subprocess.check_output),
    )
    with pytest.raises(ValueError, match="修改了快照"):
        gate["check_snapshot"](repo, snapshot, tmp_path / "output")


def test_progress_is_flushed_before_checks(repo, gate, monkeypatch):
    """耗时检查启动前立即输出快照信息，避免用户误以为提交卡死。

    Args:
        repo: 原仓库。
        gate: 门禁函数映射。
        monkeypatch: 执行与输出替换器。
    """
    messages = []

    def announce(message, **kwargs):
        """记录检查开始提示的刷新标记。

        Args:
            message: 提示内容。
            kwargs: 输出选项。
        """
        messages.append((message, kwargs.get("flush")))

    def check(*args):
        """检查开始时输出已完成刷新。

        Args:
            args: 检查执行参数。
        """
        assert len(messages) == 1 and messages[0][1] is True
        assert "检查暂存快照" in messages[0][0]
        return 0

    monkeypatch.chdir(repo)
    monkeypatch.setitem(gate["main"].__globals__, "print", announce)
    monkeypatch.setitem(gate["main"].__globals__, "check_snapshot", check)
    assert gate["main"]() == 0


@pytest.mark.parametrize("existing", ["absent", "directory", "broken-link"])
def test_dependency_links_preserve_existing_paths(
    repo, gate, tmp_path, monkeypatch, existing
):
    """依赖不存在时不造假链接，已有路径不覆盖，目录链接携带正确类型。

    Args:
        repo: 原仓库。
        gate: 门禁函数映射。
        tmp_path: 临时目录。
        monkeypatch: 进程与链接替换器。
        existing: 副本中的依赖路径状态。
    """
    from types import SimpleNamespace

    (repo / "pyproject.toml").write_text(
        "[project]\ndependencies=[]\n[project.optional-dependencies]\ndev=[]\n"
    )
    gate["git"](repo, "add", ".")
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    gate["export_index"](repo, snapshot, gate["git"](repo, "write-tree"))
    (repo / ".tools").mkdir()
    if existing == "directory":
        (snapshot / ".tools").mkdir()
        (snapshot / ".tools/keep").write_text("preserved")
    elif existing == "broken-link":
        (snapshot / ".tools").symlink_to("missing-tools")
    real_link = Path.symlink_to

    def link(path, target, target_is_directory=False):
        """验证目录类型标记，确保 Windows 不创建文件类型链接。

        Args:
            path: 链接路径。
            target: 依赖目录。
            target_is_directory: 目标是否为目录。
        """
        assert target_is_directory is True
        real_link(path, target, target_is_directory=target_is_directory)

    def run(*args, **kwargs):
        """模拟检查器成功退出。

        Args:
            args: 执行参数。
            kwargs: 执行选项。
        """
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(Path, "symlink_to", link)
    monkeypatch.setitem(
        gate["check_snapshot"].__globals__,
        "subprocess",
        SimpleNamespace(run=run, check_output=subprocess.check_output),
    )
    assert gate["check_snapshot"](repo, snapshot, tmp_path / "reports") == 0
    assert not (snapshot / ".venv").exists() and not (snapshot / ".venv").is_symlink()
    assert not (snapshot / "node_modules").is_symlink()
    if existing == "directory":
        assert not (snapshot / ".tools").is_symlink()
        assert (snapshot / ".tools/keep").read_text() == "preserved"
    elif existing == "broken-link":
        assert (snapshot / ".tools").readlink() == Path("missing-tools")
    else:
        assert (snapshot / ".tools").resolve() == repo / ".tools"
