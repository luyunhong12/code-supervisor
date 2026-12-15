"""工程清单、检查能力与实际执行证据的核对。"""

from collections import Counter
import fnmatch
import hashlib

from .adapters import REGISTRY
from .config import CHECKS, EXCLUDED, source_language

INPUTS = {
    ".yaml",
    ".yml",
    ".xml",
    ".toml",
    ".ini",
    ".json",
    ".cfg",
    ".cmake",
    ".msg",
    ".srv",
    ".action",
    ".idl",
    ".launch",
    ".sh",
    ".lock",
    ".proto",
    ".xacro",
    ".urdf",
    ".sdf",
    ".in",
    ".tsx",
    ".bash",
}
BUILD = {
    "CMakeLists.txt",
    "Makefile",
    "Dockerfile",
    ".clang-tidy",
    ".clang-format",
    ".flake8",
}


def project_inventory(root, cfg, files, output):
    """在源码范围之外也查找工程输入，列出忽略的目录，不跟随链接。

    Args:
        root: 已解析的工程根目录。
        cfg: 已验证的项目配置。
        files: 原有源码选择器的结果。
        output: 本次独立证据目录。
    """
    hashes, omitted, excluded, other, packages, builds = {}, [], [], [], [], []
    languages = set(files.values())
    stack = [root]
    while stack:
        for path in sorted(stack.pop().iterdir()):
            if path == output:
                continue
            name = path.relative_to(root).as_posix()
            if path.is_symlink() or path.name in EXCLUDED:
                excluded.append(name)
                continue
            if path.is_dir():
                stack.append(path)
                continue
            if not path.is_file():
                continue
            language = source_language(path)
            if language:
                languages.add(language)
                if name not in files:
                    if any(
                        fnmatch.fnmatch(name, pattern) for pattern in cfg["exclude"]
                    ):
                        excluded.append(name)
                    else:
                        omitted.append(name)
            elif (
                path.suffix.lower() not in INPUTS
                and path.name not in BUILD
                and not path.match("requirements*.txt")
            ):
                other.append(name)
                continue
            if path.name == "package.xml":
                packages.append(name)
            if path.name in BUILD or path.name in {"pyproject.toml", "package.json"}:
                builds.append(name)
            with path.open("rb") as stream:
                hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(
        languages=sorted(languages),
        package_manifests=sorted(packages),
        build_files=sorted(builds),
        input_hashes=hashes,
        outside_source=sorted(omitted),
        excluded=sorted(excluded),
        unclassified=sorted(other),
    )


def completeness(cfg, report):
    """分开统计配置、结果、适用性与人工审查，不把未配置项作为通过。

    Args:
        cfg: 已验证的项目配置。
        report: 含工程清单与实际结果的报告。
    """
    languages = report["inventory"]["languages"]
    checks = {name: row[2] for name, row in REGISTRY.items()}
    checks.update({name: "cpp" if name == "cpp-docs" else "python" for name in CHECKS})
    configured = set(cfg["checks"]) | {cmd["id"] for cmd in cfg["commands"]}
    states, manual = {}, []
    for name, language in checks.items():
        applicable = not language or language in languages
        if name.startswith("ros2-"):
            applicable = bool(report["inventory"].get("package_manifests"))
        states[name] = "not-configured" if applicable else "not-applicable"
    for row in report["results"]:
        name = row["id"]
        status = row["status"]
        if status == "error" and row.get("missing_tool"):
            status = "missing-tool"
        states[name] = status
        for item in row.get("exceptions", []):
            if isinstance(item, dict) and "人工" in item.get("reason", ""):
                manual.append(dict(item, check=name))
    counts = Counter(states.values())
    return dict(
        configured=len(configured),
        completed=counts["pass"] + counts["fail"],
        counts=dict(counts),
        states=dict(sorted(states.items())),
        manual_review=manual,
    )


def summary_lines(report):
    """生成终端、文本与网页共用的范围摘要。

    Args:
        report: 包含清单与检查状态的完整报告。
    """
    info, inventory = report["completeness"], report["inventory"]
    lines = [
        f"工程语言 {' / '.join(inventory['languages'])}，包清单 {len(inventory['package_manifests'])}，输入指纹 {len(inventory['input_hashes'])}",
        f"已配置 {info['configured']}，完成 {info['completed']}，人工核对 {len(info['manual_review'])}，源码范围外 {len(inventory['outside_source'])}",
    ]
    for status, label in (
        ("pass", "通过"),
        ("fail", "发现问题"),
        ("error", "执行错误"),
        ("missing-tool", "缺少工具"),
        ("not-run", "未执行"),
        ("not-configured", "候选能力未配置"),
        ("not-applicable", "不适用"),
    ):
        names = [key for key, value in info["states"].items() if value == status]
        if names:
            lines.append(f"{label} {len(names)} 项  " + ", ".join(names))
    return lines
