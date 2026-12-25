"""读取项目配置和扫描范围，拒绝越界路径与无效配置。"""

import fnmatch
import math
import re
import os
from pathlib import Path
import subprocess
import tomllib

from .adapters import REGISTRY, validate_settings

GENERATED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "build",
    "install",
    "log",
    ".generated",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    ".tools",
    ".build",
    "target",
    "dist",
    "coverage",
    ".next",
    ".nuxt",
}
# vendor 不参与自有源码扫描，但可作为隔离构建的输入。
EXCLUDED = GENERATED_DIRS | {"vendor"}
JS_SUFFIXES = {
    ".js",
    ".mjs",
    ".cjs",
    ".jsx",
    ".vue",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
}
CPP_SUFFIXES = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}
CHECKS = {"python-docs", "black", "ruff", "cpp-docs"}
PROFILE_ORDER = {"quick": 0, "full": 1, "deep": 2, "stability": 3, "release": 4}
PROFILES = set(PROFILE_ORDER)


def profile_selected(minimum, profile):
    """稳定性专项单独运行，发布模式汇总各层。

    Args:
        minimum: 配置的最低检查模式。
        profile: 本次运行模式。
    """
    if profile == "stability":
        return minimum in {"quick", "full", "stability"}
    return PROFILE_ORDER[minimum] <= PROFILE_ORDER[profile]


def inside(root, name):
    """解析工程内路径；越界路径抛出 ValueError，不要求目标已存在。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        name: 相对于工程根目录的路径，解析后不得越出工程。
    """
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"路径不在工程内：{name}")
    return path


def load(root, config_path):
    """读取并校验 TOML，返回配置；不执行配置中的命令。

    Args:
        root: 已解析的项目根目录。
        config_path: 配置文件路径，可以位于被检查工程之外。

    Returns:
        完成默认值补齐和命令结构校验的配置映射。

    Raises:
        ValueError: 配置缺项、类型无效、路径越界或检查名称未知。
        OSError: 配置文件无法读取。
    """
    cfg = tomllib.loads(config_path.read_text(encoding="utf-8"))
    if type(cfg.get("version")) is not int or cfg["version"] != 1:
        raise ValueError("配置 version 必须为 1")
    unknown = set(cfg) - {
        "version",
        "name",
        "source",
        "exclude",
        "checks",
        "policy",
        "commands",
        "required",
        "settings",
        "exceptions",
    }
    if unknown:
        raise ValueError(f"未知配置项：{sorted(unknown)}")
    for key, default in (
        ("source", ["."]),
        ("exclude", []),
        ("checks", sorted(CHECKS)),
        ("policy", []),
    ):
        cfg.setdefault(key, default)
        if not isinstance(cfg[key], list) or not all(
            isinstance(s, str) and s for s in cfg[key]
        ):
            raise ValueError(f"{key} 必须为非空字符串组成的列表")
    if not cfg["source"] or not cfg["checks"]:
        raise ValueError("source 和 checks 不得为空")
    if set(cfg["checks"]) - (CHECKS | set(REGISTRY)):
        raise ValueError("checks 中含不支持的检查器")
    for name in cfg["source"] + cfg["policy"]:
        if not inside(root, name).exists():
            raise ValueError(f"配置路径不存在：{name}")
    if "exceptions" in cfg:
        if not isinstance(cfg["exceptions"], str) or not cfg["exceptions"]:
            raise ValueError("exceptions 必须为工程内 JSON 文件路径")
        if not inside(root, cfg["exceptions"]).is_file():
            raise ValueError("exceptions 文件不存在")
        if cfg["exceptions"] not in cfg["policy"]:
            cfg["policy"].append(cfg["exceptions"])
    commands = cfg.setdefault("commands", [])
    if not isinstance(commands, list):
        raise ValueError("commands 必须使用 [[commands]] 数组")
    ids = set()
    for item in commands:
        validate_command(item, ids)
        if "cwd" in item and not inside(root, item["cwd"]).is_dir():
            raise ValueError("测试工作目录不存在")
        for path in [
            *item.get("inputs", []),
            *([item["artifact"]] if "artifact" in item else []),
        ]:
            if Path(path).is_absolute() or ".." in Path(path).parts:
                raise ValueError("构建输入和产物须为工程内相对路径")
            inside(root, path)
        if "java_source" in item:
            source = item["java_source"]
            if not isinstance(source, str) or not source:
                raise ValueError("java_source 必须是工程内的非空目录路径")
            inside(root, source)
    required = cfg.setdefault("required", {})
    if not isinstance(required, dict) or set(required) - PROFILES:
        raise ValueError("required 含未知模式")
    for names in required.values():
        if not isinstance(names, list) or any(
            not isinstance(n, str) or not n for n in names
        ):
            raise ValueError("required 各模式须为非空名称列表")
    validate_settings(cfg.setdefault("settings", {}))
    for name, key in [
        ("runtime-dependencies", "architecture"),
        ("business-contracts", "contract"),
        ("java-spring", "contract"),
        ("java-http", "contract"),
        ("java-http", "nginx"),
        ("java-http", "compose"),
        ("compose-links", "compose"),
        ("compose-links", "nginx"),
    ]:
        value = cfg["settings"].get(name, {}).get(key)
        if (
            key == "contract"
            and name in {"java-spring", "java-http"}
            and isinstance(value, dict)
        ):
            services = value.get("services")
            mappers = value.get("mappers", [])
            if (
                not isinstance(services, dict)
                or not services
                or not isinstance(mappers, list)
            ):
                raise ValueError("内联服务清单需要 services 映射和有效的 mappers 列表")
            for folder in services:
                if not inside(root, folder).is_dir():
                    raise ValueError(f"服务目录不存在 {folder}")
            paths = [*services.values(), *mappers]
            if "gateway" in value or name == "java-http":
                paths.append(value.get("gateway"))
            for path in paths:
                if not isinstance(path, str) or not inside(root, path).is_file():
                    raise ValueError(f"服务清单文件不存在 {path}")
                if path not in cfg["policy"]:
                    cfg["policy"].append(path)
            continue
        if value is not None:
            if not inside(root, value).is_file():
                raise ValueError(f"{name} 规范文件不存在：{value}")
            if value not in cfg["policy"]:
                cfg["policy"].append(value)
    if len(cfg["checks"]) != len(set(cfg["checks"])):
        raise ValueError("checks 不得重复")
    if set(ids) & set(cfg["checks"]):
        raise ValueError("命令 id 不得与检查器重名")
    return cfg


def validate_command(item, ids):
    """校验一个显式外部检查命令；非法配置抛出 ValueError。

    Args:
        item: 待校验的单条命令配置映射。
        ids: 已登记的命令标识集合，校验成功时加入当前标识。
    """
    if not isinstance(item, dict) or set(item) - {
        "id",
        "argv",
        "profile",
        "timeout",
        "finding_codes",
        "java_source",
        "test_format",
        "cwd",
        "inputs",
        "prepare",
        "verify",
        "artifact",
    }:
        raise ValueError("commands 含未知字段")
    name = item.get("id", "")
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[a-z][a-z0-9-]*", name)
        or name in ids
        or name in CHECKS
    ):
        raise ValueError(f"命令 id 无效或重复：{name}")
    ids.add(name)
    for key in ("argv", "prepare", "verify"):
        if key != "argv" and key not in item:
            continue
        argv = item.get(key)
        if (
            not isinstance(argv, list)
            or not argv
            or not all(isinstance(a, str) and a and "\0" not in a for a in argv)
        ):
            raise ValueError(f"{name}: {key} 必须是非空字符串数组")
    if "cwd" in item:
        folder = item["cwd"]
        if (
            not isinstance(folder, str)
            or not folder.strip()
            or Path(folder).is_absolute()
            or ".." in Path(folder).parts
            or "test_format" not in item
            or "inputs" in item
        ):
            raise ValueError("cwd 仅支持工程内的测试子目录")
    if "test_format" in item and (
        item["test_format"] not in ("unittest", "node-tap")
        or any("{junit}" in arg for arg in item["argv"])
    ):
        raise ValueError(
            "test_format 仅支持 unittest 或 node-tap，不能与 JUnit 同时使用"
        )
    if {"inputs", "prepare", "verify", "artifact"}.intersection(item):
        inputs = item.get("inputs")
        if (
            not isinstance(inputs, list)
            or not inputs
            or not all(isinstance(path, str) and path.strip() for path in inputs)
        ):
            raise ValueError(f"{name}: 多阶段构建必须声明 inputs")
        if "artifact" in item and (
            not isinstance(item["artifact"], str) or not item["artifact"].strip()
        ):
            raise ValueError(f"{name}: artifact 必须是工程内文件路径")
    if item.get("profile", "full") not in PROFILES:
        raise ValueError(f"{name}: profile 无效")
    timeout = item.setdefault("timeout", 120)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (float, int))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError(f"{name}: timeout 必须为有限正秒数")
    codes = item.setdefault("finding_codes", [1])
    if not isinstance(codes, list) or any(
        type(c) is not int or c <= 0 or c > 255 for c in codes
    ):
        raise ValueError(f"{name}: finding_codes 必须为正退出码列表")


# 这些名字也可能是包名或业务目录，不能仅凭目录名判定为构建产物。
AMBIGUOUS = {"log", "build", "install", "target", "dist", "coverage"}


def tracked_sources(root):
    """获取版本库中可能被默认目录规则遮蔽的文件及其父路径。

    Args:
        root: 选定的扫描根目录。
    """
    if not any(
        (folder / ".git/HEAD").is_file() or (folder / ".git").is_file()
        for folder in (root, *root.parents)
    ):
        return set()
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--", "."],
        capture_output=True,
        timeout=30,
        env={
            key: value
            for key, value in os.environ.items()
            if not key.startswith("GIT_")
        },
    )
    if result.returncode:
        raise OSError("无法读取 Git 跟踪清单：" + os.fsdecode(result.stderr))
    paths = set()
    for raw in result.stdout.split(b"\0"):
        rel = Path(os.fsdecode(raw))
        if AMBIGUOUS.intersection(rel.parts):
            path = root / rel
            paths.add(path)
            paths.update(path.parents)
    return paths


def pruned(root, path, tracked, excluded=EXCLUDED):
    """对同名目录结合源码位置及 Git 索引判定，硬排除和符号链接优先。

    Args:
        root: 项目根目录。
        path: 当前文件或目录。
        tracked: 受版本控制的路径及其父目录。
        excluded: 源码选择或构建快照的目录规则。
    """
    parts = path.relative_to(root).parts
    for i, part in enumerate(parts):
        if part not in excluded:
            continue
        if part not in AMBIGUOUS:
            return True
        module = root.joinpath(*parts[:i])
        # Maven 模块输出优先于外层目录名。仍保留 Git 明确跟踪的输入。
        if part == "target" and (module / "pom.xml").is_file():
            if path not in tracked:
                return True
            continue
        if "src" in parts[:i] or (
            root.name == "src" and not (root / "pom.xml").is_file()
        ):
            continue
        if part == "build" and build_source(module, parts[i + 1 :]):
            continue
        if path not in tracked:
            return True
    return False


def build_source(module, tail):
    """识别无 Git 索引副本中的前端构建入口和源码树。

    Args:
        module: build 所在的模块目录。
        tail: build 之后的路径分量。
    """
    if not tail:
        return (module / "package.json").is_file() or (module / "build/src").is_dir()
    if tail[0] == "src":
        return True
    if len(tail) != 1 or not (module / "package.json").is_file():
        return False
    entry = Path(tail[0])
    return entry.suffix in JS_SUFFIXES and (
        entry.stem in {"index", "build", "dev-server", "utils", "check-versions"}
        or entry.stem.startswith(("webpack.", "vite.config"))
        or entry.suffix in {".vue", ".tsx", ".jsx"}
    )


def discover(root, cfg):
    """发现范围内的 Python/C++/Java/JavaScript/Vue/TypeScript 文件，含未跟踪文件和 Python shebang。

    不遍历符号链接与默认生成目录；返回相对路径到语言的映射。
    路径不可读时传播 OSError，避免把扫描失败当作无问题。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        cfg: 已完成边界校验的工程配置映射。
    """
    found = {}
    tracked = tracked_sources(root)
    for name in cfg["source"]:
        if (root / name).is_symlink():
            continue
        source = inside(root, name)
        candidates = [source] if source.is_file() else walk(source, root, tracked)
        for path in candidates:
            rel = path.relative_to(root)
            if path.is_symlink() or pruned(root, path, tracked):
                continue
            if any(fnmatch.fnmatch(rel.as_posix(), pat) for pat in cfg["exclude"]):
                continue
            language = source_language(path)
            if language:
                found[rel.as_posix()] = language
    return dict(sorted(found.items()))


def walk(folder, root=None, tracked=None):
    """递归返回普通文件，提前剪去生成目录和符号链接。

    Args:
        folder: 要递归扫描的目录。
        root: 范围判断的根目录。
        tracked: 可复用的索引路径集合。
    """
    root = root or folder
    if tracked is None:
        tracked = tracked_sources(root)
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or pruned(root, path, tracked):
            continue
        if path.is_dir():
            yield from walk(path, root, tracked)
        elif path.is_file():
            yield path


def source_language(path):
    """根据扩展名和无扩展名文件的解释器行识别语言。

    Args:
        path: 普通文件路径。
    """
    if path.suffix == ".java":
        return "java"
    if path.suffix in CPP_SUFFIXES:
        return "cpp"
    elif path.suffix in JS_SUFFIXES:
        return "javascript"
    elif path.suffix == ".py":
        return "python"
    elif not path.suffix:
        with path.open("rb") as stream:
            first = stream.readline(256)
        if first.startswith(b"#!") and b"python" in first:
            return "python"
    return None
