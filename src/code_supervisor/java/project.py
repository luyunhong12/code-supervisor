"""识别 Maven 工程、依赖坐标和 Java 语言版本。"""

from pathlib import Path
import re
from xml.etree import ElementTree

from ..tasks import CheckError, selected_files


def production_modules(root, files, options):
    """按标准 Maven 源码目录划分待验证模块。

    Args:
        root: 工程根目录。
        files: 扫描范围内的源码和语言。
        options: 可选的生产源码列表。
    """
    modules: dict[Path, set[str]] = {}
    for name in selected_files(root, files, options, "java"):
        parts = Path(name).parts
        for index in range(len(parts) - 3):
            if parts[index : index + 3] == ("src", "main", "java"):
                modules.setdefault(Path(*parts[:index]), set()).add(name)
                break
        else:
            if "files" in options or "/src/test/java/" not in "/" + name:
                raise CheckError(f"仅支持 Maven 标准生产源码目录：{name}")
    if not modules:
        raise CheckError("缺少 src/main/java 生产源码")
    return modules


def dependencies(tree, public_groups):
    """递归读取子依赖，包括测试与传递依赖，排除根项目本身。

    Args:
        tree: dependency:tree 的 JSON 节点。
        public_groups: 用户授权发送至 OSV 的精确 groupId 集合。
    """
    if not isinstance(tree, dict) or not isinstance(tree.get("children", []), list):
        raise CheckError("依赖树节点无效")
    for child in tree.get("children", []):
        group, artifact, version = (
            child[key] for key in ("groupId", "artifactId", "version")
        )
        if not all(
            isinstance(v, str) and v.strip() for v in (group, artifact, version)
        ):
            raise CheckError("依赖坐标不完整")
        if group not in public_groups:
            raise CheckError(f"未授权查询分组 {group}，未发送本次依赖清单")
        yield f"{group}:{artifact}", version
        yield from dependencies(child, public_groups)


def java_release(root):
    """只读取根 POM 的显式 Java 版本，未知时保留默认值。

    Args:
        root: 项目目录。
    """
    pom = root / "pom.xml"
    if pom.is_file() and not pom.is_symlink():
        try:
            props = ElementTree.parse(pom).getroot().find("{*}properties")
        except ElementTree.ParseError:
            return 8
        if props is not None:
            for key in (
                "maven.compiler.release",
                "maven.compiler.source",
                "java.version",
            ):
                raw = props.findtext("{*}" + key, "").strip()
                if raw.startswith("${") and raw.endswith("}"):
                    raw = next(
                        (
                            (item.text or "").strip()
                            for item in props
                            if item.tag.split("}")[-1] == raw[2:-1]
                        ),
                        "",
                    )
                if re.fullmatch(r"[1-9][0-9]?", raw) and int(raw) >= 8:
                    return int(raw)
                if raw == "1.8":
                    return 8
    return 8
