"""验证模型资源与 GLB 结构检查。"""

import json
import struct

import pytest

from code_supervisor.twin_assets import assets, check_model


def test_model_bounds(tmp_path):
    """二进制资产需要正确对齐，视图不能超过声明边界。

    Args:
        tmp_path: 临时 GLB 目录。
    """
    path = tmp_path / "device.glb"
    metadata = json.dumps(
        dict(
            asset=dict(version="2.0"),
            buffers=[dict(byteLength=4)],
            bufferViews=[dict(buffer=0, byteLength=4)],
        )
    ).encode()
    metadata += b" " * (-len(metadata) % 4)
    binary = (
        struct.pack("<4sIII4s", b"glTF", 2, 32 + len(metadata), len(metadata), b"JSON")
        + metadata
        + struct.pack("<I4sI", 4, b"BIN\0", 123)
    )
    path.write_bytes(binary)
    check_model(tmp_path, path)
    path.write_bytes(binary[:-1])
    assert assets(tmp_path, {}, {"paths": ["device.glb"]}, tmp_path)["status"] == "fail"
    path.write_text("version https://git-lfs.github.com/spec/v1")
    with pytest.raises(ValueError, match="LFS"):
        check_model(tmp_path, path)


def test_model_links(tmp_path):
    """外部引用须在项目内并具备足够字节。

    Args:
        tmp_path: 临时 glTF 目录。
    """
    path = tmp_path / "device.gltf"
    path.write_text(
        '{"asset":{"version":"2.0"},"buffers":[{"uri":"buffer.bin","byteLength":4}],"bufferViews":[{"buffer":0,"byteOffset":1,"byteLength":4}]}'
    )
    with pytest.raises(ValueError, match="缺少资源"):
        check_model(tmp_path, path)
    (tmp_path / "buffer.bin").write_bytes(b"1234")
    with pytest.raises(ValueError, match="越界"):
        check_model(tmp_path, path)
    path.write_text('{"asset":{"version":"2.0"},"images":[{"uri":"%2e%2e/outside"}]}')
    with pytest.raises(ValueError, match="工程"):
        check_model(tmp_path, path)
