"""离线比对 npm 直接依赖和锁文件中的注册表条目。"""

import base64
import binascii
from pathlib import PurePosixPath
import re

from .checks import finding
from .config import inside
from .runtime_contracts import read_json
from .tasks import CheckError


def valid_digest(text):
    """校验单个 SRI 摘要的算法、编码和字节长度，不读取包内容。

    Args:
        text: 锁文件中的 integrity 值。
    """
    algorithm, _, encoded = text.partition("-")
    try:
        return len(base64.b64decode(encoded, validate=True)) == {
            "sha256": 32,
            "sha384": 48,
            "sha512": 64,
        }.get(algorithm)
    except (ValueError, binascii.Error):
        return False


def verify(root, files, options, output):
    """核对明确列出的模块目录，拒绝将不支持的锁文件视作成功。

    Args:
        root: 工程根路径。
        files: 入口选择的源码清单。
        options: 模块目录列表。
        output: 当前报告目录。
    """
    if "files" in options or not options.get("paths"):
        raise CheckError("npm-lock 需要通过 paths 列出 npm 工程目录")
    issues = []
    total = 0
    for folder in options["paths"]:
        prefix = PurePosixPath(folder)
        name = (prefix / "package-lock.json").as_posix()
        package = read_json(inside(root, (prefix / "package.json").as_posix()))
        lock = read_json(inside(root, name))
        if lock.get("lockfileVersion") not in (2, 3) or not isinstance(
            lock.get("packages"), dict
        ):
            raise CheckError("需要 npm v2 或 v3 锁文件")
        rows = lock["packages"]
        if not isinstance(rows.get(""), dict) or len(rows) < 2:
            raise CheckError("缺少锁文件根节点或依赖条目")
        for group in (
            "dependencies",
            "devDependencies",
            "optionalDependencies",
            "peerDependencies",
        ):
            declared = package.get(group, {})
            if declared != rows[""].get(group, {}):
                issues.append(
                    finding(
                        name, 1, "NPM-DECLARATION", f"{group} 与 package.json 不一致"
                    )
                )
            if group == "peerDependencies":
                continue
            for key, expected in declared.items():
                item = rows.get("node_modules/" + key)
                if not item or (
                    re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.+-]+)?", expected)
                    and item.get("version") != expected
                ):
                    issues.append(
                        finding(
                            name, 1, "NPM-VERSION", f"{key} 缺少锁定记录或精确版本不符"
                        )
                    )
        for key, row in rows.items():
            if not key:
                continue
            if (
                not key.startswith("node_modules/")
                or row.get("link")
                or row.get("inBundle")
                or not row.get("resolved", "").startswith(("https://", "http://"))
            ):
                raise CheckError(f"{name} 包含非注册表条目或缺失来源，需单独审查 {key}")
            total += 1
            if not row.get("version") or not valid_digest(row.get("integrity", "")):
                issues.append(
                    finding(
                        name, 1, "NPM-INTEGRITY", f"{key} 缺少版本或有效的 SHA-2 摘要"
                    )
                )
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        scope=f"核对 {total} 条锁记录，未下载或验证包内容，版本范围仅核对声明",
    )
