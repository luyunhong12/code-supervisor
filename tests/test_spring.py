"""通过 JDK 验证若依声明与跨服务绑定关系。"""

from pathlib import Path
import shutil

from code_supervisor.adapters import advanced_checks
from code_supervisor.config import discover, load


def test_spring_contracts(tmp_path):
    """核对真实解析、服务错配、权限、事务和漏扫处理。

    Args:
        tmp_path: 可修改的独立示例。
    """
    root = tmp_path / "demo"
    shutil.copytree(
        Path(__file__).resolve().parents[1] / "examples/spring-demo",
        root,
        ignore=shutil.ignore_patterns(".generated"),
    )
    cfg = load(root, root / "supervisor.toml")
    cfg["checks"] = ["java-spring"]
    files = discover(root, cfg)
    (first,) = advanced_checks(root, cfg, files, tmp_path, "quick", False)
    assert first["status"] == "pass", first
    assert first["endpoints"] == [
        dict(
            service="ruoyi-device",
            verb="GET",
            path="/device/{id}",
            params=["PathVariable:id:Long"],
        )
    ]
    for file, old, new in [
        ("device/DeviceMapper.xml", 'id="read"', 'id="other"'),
        (
            "device/DeviceController.java",
            '@RequiresPermissions("device:read")',
            "@Transactional private void run() {}",
        ),
        ("api/RemoteDevice.java", "Long id", "String id"),
        ("device/application.yml", "service: ruoyi-device", "service: other"),
        ("gateway.yml", "lb://ruoyi-device", "lb://other"),
    ]:
        path = root / file
        path.write_text(path.read_text().replace(old, new))
    (changed,) = advanced_checks(root, cfg, files, root, "quick", False)
    assert changed["status"] == "fail"
    assert {i["rule"] for i in changed["findings"]} == {
        "MYBATIS-ID",
        "SPRING-TRANSACTION",
        "RUOYI-PERMISSION",
        "FEIGN-CONTRACT",
        "NACOS-NAME",
        "GATEWAY-SERVICE",
    }
    client = root / "api/RemoteDevice.java"
    client.write_text(client.read_text().replace('"/device/{id}"', "DYNAMIC_PATH"))
    (tmp_path / "third").mkdir()
    (error,) = advanced_checks(root, cfg, files, tmp_path / "third", "quick", False)
    assert error["status"] == "error"
