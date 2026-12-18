"""核对自动生成的服务清单和报告的诊断分组。"""

import pytest
from code_supervisor.config import load
from code_supervisor.detect import draft
from code_supervisor.reporting import diagnostic_rows, diagnostic_summary, finding_kind
from code_supervisor.spring import gateway_config


def test_discover_services(tmp_path):
    """识别服务、SQL 中的路由和代理挂载，不执行任何项目命令。

    Args:
        tmp_path: 独立项目目录。
    """
    resources = tmp_path / "api/src/main/resources"
    resources.mkdir(parents=True)
    (resources / "application.yml").write_text("spring: {application: {name: demo}}")
    (resources / "DemoMapper.xml").write_text('<mapper namespace="demo"/>')
    (tmp_path / "A.java").write_text("class A {}")
    (tmp_path / "ui.js").write_text("fetch('/demo')")
    (tmp_path / "a.glb").touch()
    (tmp_path / "compose.yml").write_text(
        "services: {web: {volumes: ['./proxy.conf:/etc/nginx/nginx.conf']}}"
    )
    (tmp_path / "proxy.conf").write_text("proxy_pass http://api:80;")
    (tmp_path / "config.sql").write_text(
        "INSERT INTO config_info VALUES (1, 'gateway.yml', 'g', 'spring:\\n  cloud:\\n    gateway:\\n      routes: [{uri: lb://demo}]', 1);"
    )
    cfg = tmp_path / "out.toml"
    cfg.write_text(draft(tmp_path))
    doc = load(tmp_path, cfg)
    assert {"java-spring", "java-http", "compose-links", "twin-assets"} <= set(
        doc["required"]["deep"]
    )
    contract = doc["settings"]["java-http"]["contract"]
    assert contract["services"] == {"api": "api/src/main/resources/application.yml"}
    assert contract["mappers"] == ["api/src/main/resources/DemoMapper.xml"]
    assert gateway_config(tmp_path, contract)["routes"] == [{"uri": "lb://demo"}]
    assert "config.sql" in doc["policy"]
    cfg.write_text(cfg.read_text().replace("config.sql", "../config.sql"))
    with pytest.raises(ValueError, match="路径不在工程内"):
        load(tmp_path, cfg)
    (tmp_path / "gateway.yml").write_text(
        "spring: {cloud: {gateway: {routes: [{uri: 'lb://other'}]}}}"
    )
    cfg.write_text(draft(tmp_path))
    assert "java-http" not in load(tmp_path, cfg)["checks"]


def test_shared_spring_diagnostic():
    """相同的上游问题只配对一次，不改变原始状态或合并无关检查。"""
    issue = dict(file="A.java", line=2, message="缺少绑定", rule="FEIGN-CONTRACT")
    report = dict(
        results=[
            dict(id=name, status="fail", findings=[issue])
            for name in ("java-spring", "java-http", "java-static")
        ]
    )
    report["results"][1]["findings"].append(issue)
    rows = diagnostic_rows(report)
    assert rows[0]["findings"][0]["sources"] == ["java-spring", "java-http"]
    assert len(rows[1]["findings"]) == 1
    assert diagnostic_summary(report)["duplicates"] == 1
    assert "sources" not in issue
    assert finding_kind("black", "BLACK-FORMAT") == "formatting"
    assert finding_kind("ruff", "D205") == "documentation"
    assert finding_kind("ruff", "E701") == "formatting"
    assert finding_kind("ruff", "F821") == "functional"
    assert finding_kind("java-quality", "CHECKSTYLE-LineLengthCheck") == "formatting"


def test_node_package_working_directory(tmp_path):
    """按包目录运行明确的 Node 测试，拒绝脚本拼接和目录越界。

    Args:
        tmp_path: 测试项目。
    """
    from code_supervisor.cli import run_build

    ui = tmp_path / "ui"
    ui.mkdir()
    manifest = ui / "package.json"
    manifest.write_text('{"scripts":{"test":"node --test"}}')
    (ui / "demo.test.js").write_text(
        "require('node:test')('cwd',()=>require('node:fs').accessSync('package.json'))"
    )
    path = tmp_path / "supervisor.toml"
    path.write_text(draft(tmp_path))
    cfg = load(tmp_path, path)
    command = cfg["commands"][0]
    assert command["cwd"] == "ui" and command["id"] in cfg["required"]["deep"]
    row = run_build(tmp_path, command, tmp_path)
    assert row["status"] == "pass" and row["tests"] == 1
    path.write_text(path.read_text().replace('cwd = "ui"', 'cwd = "../ui"'))
    with pytest.raises(ValueError, match="cwd"):
        load(tmp_path, path)
    manifest.write_text('{"scripts":{"test":"node --test && echo done"}}')
    assert "[[commands]]" not in draft(tmp_path)
