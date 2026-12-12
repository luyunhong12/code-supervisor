"""提交门禁针对真实 Git 索引的隔离、失败传播和竞态验证。"""

from pathlib import Path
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
