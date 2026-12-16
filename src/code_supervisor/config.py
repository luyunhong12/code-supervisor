"""读取项目配置和扫描范围，拒绝越界路径与无效配置。"""

import fnmatch
import math
import re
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
        ("compose-links", "compose"),
        ("compose-links", "nginx"),
    ]:
        value = cfg["settings"].get(name, {}).get(key)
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
    argv = item.get("argv")
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(a, str) and a and "\0" not in a for a in argv)
    ):
        raise ValueError(f"{name}: argv 必须是非空字符串数组")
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


def discover(root, cfg):
    """发现范围内的 Python/C++/Java/JavaScript/Vue/TypeScript 文件，含未跟踪文件和 Python shebang。

    不遍历符号链接与默认生成目录；返回相对路径到语言的映射。
    路径不可读时传播 OSError，避免把扫描失败当作无问题。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        cfg: 已完成边界校验的工程配置映射。
    """
    found = {}
    for name in cfg["source"]:
        if (root / name).is_symlink():
            continue
        source = inside(root, name)
        candidates = [source] if source.is_file() else walk(source)
        for path in candidates:
            rel = path.relative_to(root)
            if path.is_symlink() or any(part in EXCLUDED for part in rel.parts):
                continue
            if any(fnmatch.fnmatch(rel.as_posix(), pat) for pat in cfg["exclude"]):
                continue
            language = source_language(path)
            if language:
                found[rel.as_posix()] = language
    return dict(sorted(found.items()))


def walk(folder):
    """递归返回普通文件，提前剪去生成目录和符号链接。

    Args:
        folder: 要递归扫描的目录。
    """
    for path in sorted(folder.iterdir()):
        if path.is_symlink() or path.name in EXCLUDED:
            continue
        if path.is_dir():
            yield from walk(path)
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
    elif path.suffix in {
        ".js",
        ".mjs",
        ".cjs",
        ".jsx",
        ".vue",
        ".ts",
        ".tsx",
        ".mts",
        ".cts",
    }:
        return "javascript"
    elif path.suffix == ".py":
        return "python"
    elif not path.suffix:
        with path.open("rb") as stream:
            first = stream.readline(256)
        if first.startswith(b"#!") and b"python" in first:
            return "python"
    return None
