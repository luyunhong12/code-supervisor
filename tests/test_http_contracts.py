"""网关前缀和脚本请求匹配回归。"""

from pathlib import Path

import pytest

from code_supervisor.http_contracts import mismatch, routing
from code_supervisor.tasks import CheckError


def test_gateway_binding(tmp_path):
    """检查路径、方法、必填参数和网关不支持的匹配模式。

    Args:
        tmp_path: 写入复杂路由的临时目录。
    """
    root = Path(__file__).resolve().parents[1] / "examples/spring-demo"
    options = {"contract": "services.json"}
    routes = routing(root, options)
    endpoints = [
        dict(
            service="ruoyi-device",
            verb="GET",
            path="/device/{id}",
            params=["RequestParam:q:String", "OptionalParam:n:int"],
        )
    ]
    request = dict(path="/monitor/device/{}", verb="GET", params=["q"])
    assert mismatch(request, routes, endpoints) is None
    for change in [
        dict(path="/bad/device/1"),
        dict(path="/monitor/devices/1"),
        dict(verb="POST"),
        dict(params=[]),
    ]:
        assert mismatch(request | change, routes, endpoints)
    assert mismatch(request, routes * 2, endpoints)
    (tmp_path / "services.json").write_text((root / "services.json").read_text())
    (tmp_path / "gateway.yml").write_text(
        (root / "gateway.yml").read_text().replace("StripPrefix=1", "RewritePath=x")
    )
    with pytest.raises(CheckError):
        routing(tmp_path, options)
