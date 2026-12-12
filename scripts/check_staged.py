"""在独立 Git 暂存区快照中执行提交门禁，不修改原工作区或暂存区。"""

import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import uuid


def git(root, *args, env=None):
    """执行 Git 命令，失败时停止门禁。

    Args:
        root: Git 工作目录。
        args: Git 参数。
        env: 可选的隔离环境变量。
    """
    return subprocess.check_output(
        ["git", "-C", str(root), *args], env=env, text=True
    ).rstrip("\n")


def clean_environment():
    """移除调用方 Git 和 Python 路径覆盖，避免副本命令访问原暂存区。"""
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_") and key not in {"PYTHONPATH", "PYTHONHOME"}
    }


def export_index(root, destination, tree):
    """从已冻结的 Git tree 创建独立索引和工作树，支持首次提交与部分暂存。

    Args:
        root: 原仓库根目录。
        destination: 空的临时目录。
        tree: 原索引的 Git tree 标识。
    """
    env = clean_environment()
    git(destination, "init", "--quiet", env=env)
    objects = Path(git(root, "rev-parse", "--git-path", "objects"))
    if not objects.is_absolute():
        objects = root / objects
    alternate = destination / ".git/objects/info/alternates"
    alternate.write_text(str(objects.resolve()) + "\n", encoding="utf-8")
    git(destination, "read-tree", tree, env=env)
    entries = git(destination, "ls-files", "--stage", "-z", env=env)
    for entry in entries.split("\0"):
        if not entry:
            continue
        metadata, name = entry.split("\t", 1)
        mode, blob, stage = metadata.split()
        if mode == "160000":
            raise ValueError("暂不支持子模块快照检查，拒绝跳过子模块后放行")
        target = destination / name
        if not target.resolve().is_relative_to(destination):
            raise ValueError(f"文件路径越出快照：{name}")
        data = subprocess.check_output(
            ["git", "-C", str(destination), "cat-file", "blob", blob], env=env
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        if mode == "120000":
            target.symlink_to(os.fsdecode(data))
            if not target.resolve().is_relative_to(destination):
                raise ValueError(f"提交包含指向快照之外的符号链接：{name}")
        else:
            target.write_bytes(data)
            target.chmod(0o755 if mode == "100755" else 0o644)


def verify_versions(snapshot):
    """按暂存的项目声明校验门禁工具版本，缺失或漂移均拒绝提交。

    Args:
        snapshot: 已检出的提交快照。
    """
    config = tomllib.loads((snapshot / "pyproject.toml").read_text())
    project = config["project"]
    requirements = project["dependencies"] + project["optional-dependencies"]["dev"]
    for requirement in requirements:
        name, separator, version = requirement.partition("==")
        if separator and name in {
            "black",
            "ruff",
            "mypy",
            "pytest",
            "coverage",
            "pre-commit",
        }:
            actual = importlib.metadata.version(name)
            if actual != version:
                raise ValueError(f"{name} 需要 {version}，当前 {actual}；请安装 .[dev]")


def check_snapshot(root, snapshot, output):
    """仅复用依赖目录，在快照内执行相同的 supervisor 和类型检查。

    Args:
        root: 原仓库目录，仅用于寻找已安装依赖。
        snapshot: 暂存源码副本。
        output: 保留的报告目录。
    """
    verify_versions(snapshot)
    for relative in (
        ".venv",
        ".tools",
        "node_modules",
        "examples/frontend-demo/node_modules",
    ):
        source, target = root / relative, snapshot / relative
        if source.is_dir() and not target.exists() and not target.is_symlink():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(source.resolve(), target_is_directory=True)
    env = clean_environment()
    env.update(PYTHONPATH=str(snapshot / "src"), PYTHONDONTWRITEBYTECODE="1")
    env["FRONTEND_NODE_MODULES"] = str(snapshot / "examples/frontend-demo/node_modules")
    commands = [
        [
            sys.executable,
            "-m",
            "code_supervisor.cli",
            "check",
            str(snapshot),
            "--profile",
            "full",
            "--run-commands",
            "--output",
            str(output),
        ],
        [
            sys.executable,
            "-m",
            "mypy",
            "src/code_supervisor",
            "--ignore-missing-imports",
            "--no-error-summary",
            "--cache-dir",
            str(output / "mypy-cache"),
        ],
    ]
    for command in commands:
        code = subprocess.run(command, cwd=snapshot, env=env, check=False).returncode
        if code:
            return code
    if git(snapshot, "write-tree", env=env) != git(root, "write-tree") or git(
        snapshot, "diff", "--name-only", env=env
    ):
        raise ValueError("检查命令修改了快照源码，拒绝使用修改后的结果放行")
    return 0


def main():
    """冻结暂存树、执行门禁并确认检查期间索引未变化，失败保留报告。"""
    try:
        root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
        tree = git(root, "write-tree")
        output = root / ".generated/commit-gate" / uuid.uuid4().hex
        output.mkdir(parents=True)
        (output / "index.json").write_text(json.dumps({"tree": tree}) + "\n")
        print(f"检查暂存快照 {tree}；报告：{output}", flush=True)
        with tempfile.TemporaryDirectory(prefix="supervisor-staged-") as temporary:
            snapshot = Path(temporary)
            export_index(root, snapshot, tree)
            code = check_snapshot(root, snapshot, output)
        if git(root, "write-tree") != tree:
            raise ValueError("检查期间暂存区发生变化，请重新检查后提交")
        return code
    except (
        OSError,
        ValueError,
        subprocess.CalledProcessError,
        importlib.metadata.PackageNotFoundError,
    ) as exc:
        print(f"提交检查失败：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
