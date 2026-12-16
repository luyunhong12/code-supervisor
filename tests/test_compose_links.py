"""服务依赖和容器网络声明测试。"""

import pytest

from code_supervisor.compose_links import compose
from code_supervisor.tasks import CheckError


def test_compose_links(tmp_path):
    """主机端口、服务网络、循环依赖和健康条件均需核对。

    Args:
        tmp_path: 临时 Compose 和代理配置目录。
    """
    (tmp_path / "stack.yml").write_text("""
services:
  ui:
    depends_on:
      backend: {condition: service_healthy}
      missing: {condition: service_started}
  backend:
    depends_on: [ui]
    networks: [other]
    ports: ["18080:8080"]
    expose: ["8081/udp"]
""")
    nginx = tmp_path / "proxy.conf"
    nginx.write_text(
        "# proxy_pass http://old;\nproxy_pass http://backend:18080;\nproxy_pass http://absent/;"
    )
    options = dict(proxy="ui", compose="stack.yml", nginx="proxy.conf")
    args = (tmp_path, {}, options, tmp_path)
    result = compose(*args)
    assert result["status"] == "fail"
    assert {item["rule"] for item in result["findings"]} == {
        "PROXY-NETWORK",
        "COMPOSE-CYCLE",
        "COMPOSE-HEALTH",
        "PROXY-PORT",
        "PROXY-SERVICE",
        "COMPOSE-DEPENDENCY",
    }
    nginx.write_text("proxy_pass http://backend:8080;")
    assert [
        f["rule"] for f in compose(*args)["findings"] if f["rule"].startswith("PROXY")
    ] == ["PROXY-NETWORK"]
    nginx.write_text("proxy_pass http://$target;")
    with pytest.raises(CheckError):
        compose(*args)


def test_compose_condition(tmp_path):
    """拒绝拼错的健康依赖条件。

    Args:
        tmp_path: 独立部署清单。
    """
    (tmp_path / "stack.yml").write_text(
        "services: {ui: {depends_on: {api: {condition: healthy}}}, api: {}}"
    )
    (tmp_path / "proxy.conf").write_text("proxy_pass http://api;")
    with pytest.raises(CheckError, match="依赖条件"):
        compose(
            tmp_path,
            {},
            dict(proxy="ui", compose="stack.yml", nginx="proxy.conf"),
            tmp_path,
        )
