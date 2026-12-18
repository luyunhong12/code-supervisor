"""项目归属、摘要判据和自动配置的反例验证。"""

import hashlib
import json

import tomlkit

from code_supervisor import audit, cli, detect, vendor_audit


def test_inventory_identity(tmp_path, monkeypatch):
    """核对清单摘要分类、文件头读取后的内容指纹及零项分组。

    Args:
        tmp_path: 临时项目。
        monkeypatch: 注入检查命令。
    """
    folder = tmp_path / "custom/lib"
    folder.mkdir(parents=True)
    (folder / "LICENSE").write_text("sample")
    (folder / "code.js").write_text("const n=1")
    (folder / "app.min.js").write_text("const v=2")
    package = dict(
        name="demo",
        folder="lib",
        version="1",
        source="https://example.org/source",
        license="sample",
        license_file="LICENSE",
        sha256=vendor_audit.digest(folder)["sha256"],
    )
    config = dict(
        version=1,
        source=["."],
        checks=["third-party"],
        settings={"third-party": dict(directory="custom", packages=[package])},
    )
    (tmp_path / "supervisor.toml").write_text(tomlkit.dumps(config))
    monkeypatch.setattr(
        "sys.argv", ["supervisor", "check", str(tmp_path), "--profile", "full"]
    )
    assert cli.main() == 0
    report = next((tmp_path / ".generated/supervisor").glob("*/report.json"))
    inventory = json.loads(report.read_text())["inventory"]
    assert inventory["source_categories"] == {
        "custom/lib/code.js": "third_party",
        "custom/lib/app.min.js": "minified",
    }
    assert (
        inventory["input_hashes"]["custom/lib/code.js"]
        == hashlib.sha256(b"const n=1").hexdigest()
    )
    assert (
        "功能与质量 0 条，排版格式 0 条，文档规范 0 条，配置警告 0 条"
        in report.with_suffix(".txt").read_text()
    )


def test_digest_counterexamples():
    """拒绝非文件输入、非 SHA 摘要、错误比较关系和非校验变量。"""
    for expr in [
        "read()",
        "a.x()",
        "a.hexdigest()",
        "a.sha(data).hexdigest()",
        "hashlib.sha256().hexdigest()",
        "hashlib.sha256(a.read()).digest()",
        "hashlib.sha256(a).hexdigest()",
        "hashlib.sha256(read()).hexdigest()",
        "hashlib.sha256(a.get()).hexdigest()",
    ]:
        assert not audit.python_digests(f"assert {expr} == 'v'")
    check = "hashlib.sha512(file.read()).hexdigest()"
    assert not audit.python_digests(f"assert {check} < 'v'")
    assert not audit.python_digests(f"assert 1 == {check} == 'v'")
    assert audit.python_digests(f"assert 'v' != {check}") == {(1, "v")}
    assert not audit.python_digests(
        f"for a,token in [(1,'v')]: assert {check} == token"
    )
    source = f"""
for a,digest in [(1,'unused')]: pass
for digest in ['v']: assert {check} == digest
for a,digest in [(0,), (2,unknown), (3,'valid'), other]:
    assert {check} == digest
"""
    assert audit.python_digests(source) == {(4, "valid")}


def test_ambiguous_config(tmp_path):
    """同名非服务配置、非 Mapper 和不相关挂载不纳入服务契约。

    Args:
        tmp_path: 待扫描工程。
    """
    resources = tmp_path / "src/main/resources"
    resources.mkdir(parents=True)
    app = "spring: {application: {name: api}}"
    (resources / "application.yml").write_text(app)
    (resources / "other.yml").write_text(app)
    (tmp_path / "application.yml").write_text(app)
    (tmp_path / "DemoMapper.xml").write_text('<mapper namespace="x"/>')
    (resources / "EmptyMapper.xml").write_text("<other/>")
    (tmp_path / "Demo.java").touch()
    (tmp_path / "a.conf").write_text("proxy_pass http://a:80;")
    (tmp_path / "other.txt").write_text("proxy_pass http://a:80;")
    (tmp_path / "compose.yml").write_text(
        "services: {web: {volumes: ['a.conf:/etc/other/a.conf','other.txt:/etc/nginx/other.txt']}}"
    )
    (tmp_path / "other.yml").write_text(
        "services: {web: {volumes: ['a.conf:/etc/nginx/a.conf']}}"
    )
    result = detect.draft(tmp_path)
    assert "存在多个网关配置" not in result and "compose-links" not in result
    contract = tomlkit.parse(result)["settings"]["java-spring"]["contract"]
    assert contract == {
        "services": {".": "src/main/resources/application.yml"},
        "mappers": [],
    }


def test_resource_exit_gap(tmp_path, monkeypatch):
    """进程释放资源后只用剩余时间回收，记录最后一次采样间隔。

    Args:
        tmp_path: 采样证据目录。
        monkeypatch: 模拟进程退出与资源读取的竞态。
    """
    import subprocess
    from unittest.mock import Mock
    import pytest
    from code_supervisor import resources

    monitor = resources.Monitor(tmp_path, 0.01)
    proc = Mock(pid=1)
    proc.wait.side_effect = [subprocess.TimeoutExpired("demo", 0.01), 0]
    monkeypatch.setattr(
        resources, "time", Mock(monotonic=Mock(side_effect=[1, 1, 1.09, 1.095]))
    )
    monkeypatch.setattr(resources, "read_sample", Mock(side_effect=ProcessLookupError))
    assert monitor.collect(proc, 0.1) == 0
    assert proc.wait.call_args.kwargs["timeout"] == pytest.approx(0.01)
    assert monitor.max_gap_ms == pytest.approx(95)


def test_reject_unresolved_routes(tmp_path):
    """未知路由格式和不完整索引不得当作有效绑定。

    Args:
        tmp_path: 网关配置目录。
    """
    import pytest
    from code_supervisor import http_contracts as http
    from code_supervisor.tasks import CheckError

    settings = dict(contract=dict(services={"api": "app.yml"}, gateway="gateway.yml"))
    gateway = tmp_path / "gateway.yml"
    for route in [
        dict(predicates=["Host=/sample/**"]),
        dict(predicates=[{}]),
        dict(predicates=["Path=/demo/**"], filters=[{}]),
        dict(predicates=["Path=/demo/**"], filters=["StripPrefix=1", "StripPrefix=2"]),
    ]:
        gateway.write_text(
            json.dumps(
                dict(
                    spring=dict(
                        cloud=dict(
                            gateway=dict(routes=[dict(uri="lb://demo", **route)])
                        )
                    )
                )
            )
        )
        with pytest.raises(CheckError):
            http.routing(tmp_path, settings)
    call = dict(verb="GET", path="/api/test", params=[])
    routes = [("/api", 1, "demo")]
    item = dict(service="demo", path="/test", verb="GET", params=[])
    wildcard = item | dict(verb="*", params=["RequestParam:mandatory:String"])
    assert http.mismatch(call, routes, [item, wildcard], partial=True) is None
    with pytest.raises(http.Unresolved):
        http.mismatch(call, routes, [], partial=True)
    with pytest.raises(http.Unresolved, match="avatar"):
        http.mismatch(
            call, routes, [item | dict(params=["RequestParam:avatar:MultipartFile"])]
        )


def test_proxy_boundaries():
    """核对配置边界和代理行号，保留最大允许长度的变量值。"""
    import pytest
    from code_supervisor.compose_links import proxy_targets
    from code_supervisor.tasks import CheckError

    for text in [
        "}",
        "server { proxy_pass http://a;",
        "proxy_pass http://a; missing",
        "server { bad }",
        "set bad value; proxy_pass http://a;",
        "set $a; proxy_pass http://a;",
        "server {}",
    ]:
        with pytest.raises(CheckError):
            proxy_targets(text)
    value = "a" * 8192
    assert proxy_targets(f"set $a {value};\nproxy_pass $a;") == [(2, value)]
    with pytest.raises(CheckError):
        proxy_targets(f"set $a {value}; proxy_pass $a$a;")


def test_manifest_requirements(tmp_path):
    """缺少服务和路由或路径错误时，拒绝内联服务清单。

    Args:
        tmp_path: 临时项目。
    """
    import pytest
    from code_supervisor.config import load

    path = tmp_path / "supervisor.toml"
    (tmp_path / "app.yml").touch()
    for contract in [
        dict(services={}),
        dict(services="app.yml"),
        dict(services={".": "app.yml"}, mappers="demo"),
        dict(services={".": "app.yml"}),
        dict(services={".": "app.yml"}, gateway="absent.yml"),
    ]:
        path.write_text(
            tomlkit.dumps(
                dict(
                    version=1,
                    source=["."],
                    checks=["java-http"],
                    settings={"java-http": dict(contract=contract)},
                )
            )
        )
        with pytest.raises(ValueError, match="服务清单"):
            load(tmp_path, path)


def test_nacos_ambiguity_keeps_endpoint(tmp_path, monkeypatch):
    """重名的远程配置需保留诊断位置和已经确认的控制器映射。

    Args:
        tmp_path: 服务目录。
        monkeypatch: 注入固定的 Java 索引结果。
    """
    from unittest.mock import Mock
    from code_supervisor import spring

    (tmp_path / "app.yml").write_text("spring.application.name: api")
    (tmp_path / "config.sql").write_text(
        "INSERT INTO config_info VALUES (1, 'gateway.yml', 'g', 'spring: {cloud: {gateway: {routes: [{uri: lb://api}]}}}', 1);\n"
        "INSERT INTO config_info VALUES (2, 'api.yml', 'g', 'path: /v1', 1);\n"
        "INSERT INTO config_info VALUES (3, 'api.yml', 'b', 'path: /v2', 1);\n"
    )
    path = tmp_path / "Demo.java"
    path.touch()
    (tmp_path / "spring.tsv").write_text(
        f"{path}\t1\tendpoint\t\tGET\t/status\t\ttrue\n{path}\t1\tdone\n"
    )
    monkeypatch.setattr(spring, "execute", Mock(return_value=dict(status="pass")))
    contract = dict(services={".": "app.yml"}, gateway="config.sql")
    result = spring.spring(
        tmp_path, {"Demo.java": "java"}, dict(contract=contract), tmp_path
    )
    assert result["status"] == "error"
    assert result["unparsed"] == [
        dict(file="config.sql", line=1, reason="api Nacos 配置存在重名记录")
    ]
    assert result["endpoints"] == [
        dict(service="api", verb="GET", path="/status", params=[])
    ]
    (tmp_path / "config.sql").write_text("")
    result = spring.spring(
        tmp_path, {"Demo.java": "java"}, dict(contract=contract), tmp_path
    )
    assert result["unparsed"] == [
        dict(file="config.sql", line=1, reason="无法唯一确定 Nacos 网关配置")
    ]
