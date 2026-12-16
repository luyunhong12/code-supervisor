"""Java 扫描范围、配置和 JDK 实际解析回归。"""

import tomllib
from unittest.mock import Mock

import pytest

from code_supervisor.adapters import advanced_checks, validate_settings
from code_supervisor.config import discover, load
from code_supervisor.detect import draft, java_template
from code_supervisor.java import java_static
from code_supervisor.onboarding import detect_language


def test_maven_detection(tmp_path):
    """核对聚合工程、混合语言配置及命令授权。

    Args:
        tmp_path: 临时 Maven 工程目录。
    """
    (tmp_path / "pom.xml").write_text("<project/>")
    (tmp_path / "Foo.java").write_text("class Foo {}")
    (tmp_path / "target").mkdir()
    (tmp_path / "target/Generated.java").write_text("invalid")
    assert detect_language(tmp_path) == "java"
    assert draft(tmp_path) == java_template(tmp_path)
    (tmp_path / "ui.vue").write_text("<template/>")
    path = tmp_path / "supervisor.toml"
    path.write_text(draft(tmp_path))
    cfg = load(tmp_path, path)
    assert {"frontend-docs", "java-static"} <= set(cfg["checks"])
    assert cfg["required"]["quick"] == ["java-static"]
    assert "maven-verify" in cfg["required"]["full"]
    assert cfg["commands"][0]["argv"][-1] == "verify"
    assert discover(tmp_path, cfg) == {"Foo.java": "java", "ui.vue": "javascript"}


def test_java_parser(tmp_path):
    """验证真实 JDK 无需 Spring 依赖，且诊断行号和版本正确。

    Args:
        tmp_path: 独立源码和报告目录。
    """
    (tmp_path / "正常 文件.java").write_text(
        'import missing.Bean; @Bean class A { String s = "if (true);"; }'
    )
    (tmp_path / "B.java").write_text(
        "class B { void run() {\nif (true);\ntry {} catch(Exception e) {} } }"
    )
    (tmp_path / "C.java").write_text("record C(int id) {}")
    cfg = tomllib.loads(draft(tmp_path))
    assert "commands" not in cfg
    files = discover(tmp_path, dict(source=["."], exclude=[]))
    (result,) = advanced_checks(tmp_path, cfg, files, tmp_path, "quick", False)
    assert result["status"] == "fail", result
    assert {(f["file"], f["line"], f["rule"]) for f in result["findings"]} == {
        ("B.java", 2, "JAVA-EMPTY-IF"),
        ("B.java", 3, "JAVA-EMPTY-CATCH"),
        ("C.java", 1, "JAVA-SYNTAX"),
    }
    assert (
        java_static(tmp_path, files, {"release": 17, "files": ["C.java"]}, tmp_path)[
            "status"
        ]
        == "pass"
    )


def test_java_validation(tmp_path, monkeypatch):
    """无效配置、越界范围与缺失工具不能通过。

    Args:
        tmp_path: 临时检查目录。
        monkeypatch: 临时替换工具搜索路径的测试夹具。
    """
    for invalid in (True, 7, "8", 8.5):
        with pytest.raises(ValueError):
            validate_settings({"java-static": {"release": invalid}})
    files = {"A.java": "java"}
    for subset in ([], ["B.java"]):
        with pytest.raises(ValueError):
            java_static(tmp_path, files, {"files": subset}, tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    result = java_static(tmp_path, files, {}, tmp_path)
    assert result["status"] == "error"
    assert result["missing_tool"] == "java"


def test_incomplete_java_report(tmp_path, monkeypatch):
    """解析器返回成功但漏扫源文件时拒绝通过。

    Args:
        tmp_path: 临时报告目录。
        monkeypatch: 模拟返回不完整证据的解析器。
    """
    (tmp_path / "diagnostics.tsv").write_text("0\tOK\n")
    monkeypatch.setattr(
        "code_supervisor.java.execute", Mock(return_value={"status": "pass"})
    )
    result = java_static(tmp_path, {"A.java": "java", "B.java": "java"}, {}, tmp_path)
    assert result["status"] == "error"
    assert "未覆盖" in result["reason"]
