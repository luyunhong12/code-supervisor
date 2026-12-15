"""按项目维护的第三方清单核对离线目录、版本和许可证文件。"""

import hashlib
from pathlib import Path
import re
from urllib.parse import urlsplit

from .checks import finding
from .config import inside, source_language
from .tasks import save


def digest(folder, sources=None):
    """计算有序相对路径与文件内容的 SHA-256 摘要，不跟随符号链接。

    Args:
        folder: 一个依赖的完整源码目录。
        sources: 可选输出映射，记录参与摘要的可识别源码和语言。
    """
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("第三方依赖需要真实目录")
    pending = [folder]
    files = []
    while pending:
        for child in pending.pop().iterdir():
            if child.is_symlink():
                raise ValueError(f"依赖目录含符号链接 {child.name}")
            if child.is_dir():
                pending.append(child)
            elif child.is_file():
                files.append(child)
            else:
                raise ValueError(f"依赖含非常规文件 {child.name}")
    if not files:
        raise ValueError("依赖目录为空")
    result = hashlib.sha256()
    for path in sorted(files):
        if sources is not None and (language := source_language(path)):
            sources[path.relative_to(folder).as_posix()] = language
        name = path.relative_to(folder).as_posix().encode()
        result.update(len(name).to_bytes(8, "big"))
        result.update(name)
        with path.open("rb") as stream:
            result.update(hashlib.file_digest(stream, "sha256").digest())
    return dict(sha256=result.hexdigest(), files=len(files))


def validate(options):
    """校验清单完整性及路径和来源的声明格式。

    Args:
        options: 依赖根目录、直接子目录和固定摘要。
    """
    root = options.get("directory")
    packages = options.get("packages")
    if (
        not isinstance(root, str)
        or not root.strip()
        or Path(root).is_absolute()
        or ".." in Path(root).parts
        or not isinstance(packages, list)
        or not packages
    ):
        raise ValueError("third-party 需要相对目录 directory 和非空 packages")
    folders = set()
    fields = {
        "name",
        "version",
        "source",
        "license",
        "license_file",
        "folder",
        "sha256",
    }
    for package in packages:
        if (
            not isinstance(package, dict)
            or set(package) != fields
            or any(not isinstance(v, str) or not v.strip() for v in package.values())
        ):
            raise ValueError("第三方清单字段不完整或含未知项")
        folder = package["folder"]
        if folder in folders or Path(folder).name != folder or folder in {".", ".."}:
            raise ValueError("folder 必须是唯一的直接子目录名")
        folders.add(folder)
        source = urlsplit(package["source"])
        if (
            source.scheme not in {"http", "https"}
            or not source.hostname
            or source.username is not None
            or source.query
            or source.fragment
        ):
            raise ValueError("请提供不含凭证和查询参数的 HTTP 或 HTTPS 来源")
        license_path = Path(package["license_file"])
        if (
            license_path.is_absolute()
            or ".." in license_path.parts
            or not re.fullmatch("[a-fA-F0-9]{64}", package["sha256"])
        ):
            raise ValueError("许可证路径或源码树 SHA-256 无效")


def audit(root, files, options, output):
    """比对第三方依赖实际目录、清单、版本和完整性。

    Args:
        root: 工程根目录。
        files: 项目源码清单。
        options: 第三方目录和依赖清单。
        output: 独立报告目录。
    """
    validate(options)
    name = options["directory"]
    folder = inside(root, name)
    if (root / name).is_symlink() or not folder.is_dir():
        raise ValueError("无法检查第三方目录")
    actual = {p.name for p in folder.iterdir() if p.is_symlink() or p.is_dir()}
    expected = {p["folder"] for p in options["packages"]}
    issues = []
    records = []
    versions = {}
    registered = {}
    for child in sorted(folder.iterdir()):
        if not child.is_symlink() and child.is_file() and source_language(child):
            issues.append(
                finding(
                    child.relative_to(root).as_posix(),
                    1,
                    "VENDOR-LOOSE",
                    "依赖根目录的源码未纳入任何包摘要",
                )
            )
    for child in sorted(actual - expected):
        issues.append(
            finding(str(Path(name) / child), 1, "VENDOR-UNKNOWN", "第三方目录未登记")
        )
    for package in options["packages"]:
        path = folder / package["folder"]
        rel = path.relative_to(root).as_posix()
        version = versions.setdefault(package["name"], package["version"])
        if version != package["version"]:
            issues.append(
                finding(rel, 1, "VENDOR-VERSION", f"{package['name']} 同时登记多个版本")
            )
        if not path.exists():
            issues.append(finding(rel, 1, "VENDOR-MISSING", "清单中的依赖目录不存在"))
            continue
        sources = {}
        observed = digest(path, sources)
        registered.update({f"{rel}/{file}": lang for file, lang in sources.items()})
        records.append(dict(expected=package, observed=observed, sources=sources))
        if observed["sha256"] != package["sha256"].lower():
            issues.append(
                finding(rel, 1, "VENDOR-DRIFT", "目录路径或文件内容与登记摘要不同")
            )
        license_file = inside(path, package["license_file"])
        if not license_file.is_file() or not license_file.read_bytes().strip():
            issues.append(finding(rel, 1, "VENDOR-LICENSE", "缺少非空许可证文件"))
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        evidence=save(output, "vendor", records),
        vendor_sources=registered,
        vendor_outside_source=sorted(registered.keys() - files.keys()),
        scope="离线核对直接子目录和锁定摘要，来源、版本及许可证名称为人工声明，未查询漏洞或验证上游真实性",
    )
