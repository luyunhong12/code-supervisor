"""流式核对本地 glTF 2 资产、外部资源和 Git LFS 占位文件。"""

import base64
import json
from pathlib import Path
import struct
from urllib.parse import unquote, urlsplit

from .checks import finding
from .config import inside
from .tasks import CheckError


def model_data(path):
    """读取模型的 JSON 块并检查 GLB 容器边界。

    Args:
        path: 已确认位于项目内的普通模型文件。
    """
    size = path.stat().st_size
    with path.open("rb") as stream:
        if stream.read(64).startswith(b"version https://git-lfs.github.com/spec/v1"):
            raise ValueError("仅有 Git LFS 指针，请获取实际模型")
        stream.seek(0)
        if path.suffix.lower() == ".gltf":
            return json.load(stream), None
        magic, version, length = struct.unpack("<4sII", stream.read(12))
        if magic != b"glTF" or version != 2 or size != length:
            raise ValueError("GLB 头或文件长度错误")
        document = None
        binary = None
        while stream.tell() < size:
            length, tag = struct.unpack("<I4s", stream.read(8))
            if length % 4 or stream.tell() + length > size:
                raise ValueError("GLB 块越界或未对齐")
            if document is None:
                if tag != b"JSON":
                    raise ValueError("GLB 首块不是 JSON")
                document = json.loads(stream.read(length))
            else:
                if tag == b"JSON" or (tag == b"BIN\x00" and binary is not None):
                    raise ValueError("GLB 块重复")
                if tag == b"BIN\x00":
                    binary = length
                stream.seek(length, 1)
        if not isinstance(document, dict):
            raise ValueError("GLB 缺少 JSON 数据")
        return document, binary


def resource_size(root, path, uri):
    """核对内嵌资源或工程内的相对 URI，不访问网络。

    Args:
        root: 工程根目录。
        path: 引用资源的模型路径。
        uri: 缓冲区或纹理地址。
    """
    if uri.startswith("data:"):
        header, body = uri.split(",", 1)
        if not header.endswith(";base64"):
            raise ValueError("仅支持 base64 内嵌资源")
        return len(base64.b64decode(body, validate=True))
    parsed = urlsplit(uri)
    name = Path(unquote(parsed.path))
    if parsed.scheme or parsed.netloc or name.is_absolute():
        raise ValueError("资源必须使用工程内相对路径")
    target = inside(root, path.parent / name)
    if not target.is_file():
        raise ValueError(f"缺少资源 {name}")
    with target.open("rb") as stream:
        if stream.read(64).startswith(b"version https://git-lfs.github.com/spec/v1"):
            raise ValueError(f"资源仅有 Git LFS 指针 {name}")
    return target.stat().st_size


def check_model(root, path):
    """核对缓冲区声明、视图范围和图像引用。

    Args:
        root: 工程根目录。
        path: 当前模型路径。
    """
    doc, binary = model_data(path)
    if doc["asset"]["version"] != "2.0":
        raise ValueError("仅支持 glTF 2.0")
    lengths = []
    for item in doc.get("buffers", []):
        size = item["byteLength"]
        actual = (
            resource_size(root, path, item["uri"])
            if "uri" in item
            else binary if not lengths else None
        )
        if (
            type(size) is not int
            or size < 1
            or actual is None
            or actual < size
            or ("uri" not in item and actual - size > 3)
        ):
            raise ValueError("缓冲区长度错误")
        lengths.append(size)
    views = doc.get("bufferViews", [])
    for view in views:
        index, start, length = (
            view["buffer"],
            view.get("byteOffset", 0),
            view["byteLength"],
        )
        if (
            any(type(v) is not int or v < 0 for v in (index, start, length))
            or not length
            or index >= len(lengths)
            or start + length > lengths[index]
        ):
            raise ValueError("缓冲区视图越界")
    for image in doc.get("images", []):
        if "uri" in image:
            if not resource_size(root, path, image["uri"]):
                raise ValueError("空纹理")
        elif type(image.get("bufferView")) is not int or not 0 <= image[
            "bufferView"
        ] < len(views):
            raise ValueError("纹理视图引用无效")


def assets(root, files, options, output):
    """检查显式列出的本地模型。

    Args:
        root: 工程根目录。
        files: 业务源码范围，模型通过 paths 指定。
        options: glTF 和 GLB 模型相对路径。
        output: 本轮报告目录。
    """
    paths = options.get("paths")
    if not paths or "files" in options:
        raise CheckError("twin-assets 需要显式 paths 列表，不使用 files")
    issues = []
    for name in paths:
        path = inside(root, name)
        if path.suffix.lower() not in {".glb", ".gltf"} or not path.is_file():
            raise CheckError(f"模型无效或缺失 {name}")
        try:
            check_model(root, path)
        except (ValueError, TypeError, KeyError, struct.error) as exc:
            issues.append(finding(name, 1, "TWIN-ASSET", str(exc)))
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        scope=f"核对 {len(paths)} 个模型的文件完整性及资源边界。",
    )
