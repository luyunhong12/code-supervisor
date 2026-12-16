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


def test_chinese_javadoc(tmp_path):
    """验证接口隐式公开方法、异常、参数和返回值的中文说明。

    Args:
        tmp_path: 用于真实 JDK 检查的源码目录。
    """
    (tmp_path / "Service.java").write_text(
        """interface Service {
    /** Reads a device.
     * @param other 无关参数
     * @return value
     */
    int read(long id) throws Exception;
    /** 读取设备。
     * @param id 设备编号
     * @return 状态
     * @throws Exception 读取失败
     */
    int valid(long id) throws Exception;
}
""",
        encoding="utf-8",
    )
    result = java_static(
        tmp_path, {"Service.java": "java"}, {"javadoc": True}, tmp_path
    )
    assert result["status"] == "fail"
    assert {item["line"] for item in result["findings"]} == {6}
    assert {item["rule"] for item in result["findings"]} == {
        "JAVA-DOC-PARAM",
        "JAVA-DOC-RETURN",
        "JAVA-DOC-SUMMARY",
        "JAVA-DOC-THROWS",
    }
    with pytest.raises(ValueError):
        validate_settings({"java-static": {"javadoc": "false"}})


def test_java_quality_reports(tmp_path):
    """核对四类诊断、报告缺失、漏扫和字节码解析错误。

    Args:
        tmp_path: 模拟本轮工具输出的隔离目录。
    """
    from pathlib import Path
    from code_supervisor.java_quality import module_findings
    from code_supervisor.tasks import CheckError

    target = tmp_path / "target"
    (target / "pmd/rulesets").mkdir(parents=True)
    for file in (
        "supervisor-pmd.xml",
        "supervisor-checkstyle.xml",
        "target/pmd/rulesets/001-supervisor-pmd.xml",
        "target/checkstyle-checker.xml",
    ):
        (tmp_path / file).write_text("<rules/>")
    name = "src/main/java/A.java"
    path = tmp_path / name
    (target / "checkstyle-result.xml").write_text(
        f'<checkstyle><file name="{path}"><error source="test.MethodName" line="2" message="bad"/></file></checkstyle>'
    )
    (target / "pmd.xml").write_text(
        f'<pmd xmlns="urn:pmd"><file name="{path}"><violation rule="CyclomaticComplexity" beginline="3">bad</violation></file></pmd>'
    )
    (target / "cpd.xml").write_text(
        f'<pmd-cpd><file path="{path}"/><duplication tokens="110"><file line="4" path="{path}"/><file line="8" path="{path}"/></duplication></pmd-cpd>'
    )
    with pytest.raises(CheckError, match="缺少"):
        list(module_findings(tmp_path, Path("."), {name}))
    bugs = target / "spotbugsXml.xml"
    bugs.write_text(
        '<BugCollection><Errors errors="0" missingClasses="0"/><FindBugsSummary total_classes="1" total_bugs="1"/><BugInstance type="NP_ALWAYS_NULL"><SourceLine sourcepath="A.java" start="5"/></BugInstance></BugCollection>'
    )
    issues = list(module_findings(tmp_path, Path("."), {name}))
    assert {i["file"] for i in issues} == {name}
    assert [(i["rule"], i["line"]) for i in issues] == [
        ("CHECKSTYLE-MethodName", 2),
        ("PMD-CyclomaticComplexity", 3),
        ("CPD-DUPLICATE", 4),
        ("CPD-DUPLICATE", 8),
        ("SPOTBUGS-NP_ALWAYS_NULL", 5),
    ]
    with pytest.raises(CheckError, match="漏扫"):
        list(module_findings(tmp_path, Path("."), {name, "src/main/java/B.java"}))
    bugs.write_text(
        bugs.read_text().replace('missingClasses="0"', 'missingClasses="1"')
    )
    with pytest.raises(CheckError, match="SpotBugs"):
        list(module_findings(tmp_path, Path("."), {name}))


def test_java_quality_authorization_and_stale_files(tmp_path, monkeypatch):
    """未授权时不运行 Maven，旧构建报告不进入新副本。

    Args:
        tmp_path: 临时工程和本次报告目录。
        monkeypatch: 替换 Maven 进程调用。
    """
    output = tmp_path / ".generated"
    output.mkdir()
    source = "src/main/java/A.java"
    (tmp_path / "src/main/java").mkdir(parents=True)
    (tmp_path / "target").mkdir()
    inputs = [
        "src",
        "pom.xml",
        "supervisor-pmd.xml",
        "supervisor-checkstyle.xml",
        "target",
    ]
    for name in [source, *inputs[1:4], "target/checkstyle-result.xml"]:
        (tmp_path / name).write_text("stale")
    cfg = {"checks": ["java-quality"], "settings": {"java-quality": {"inputs": inputs}}}
    runner = Mock(return_value={"status": "pass"})
    monkeypatch.setattr("code_supervisor.java_quality.execute", runner)
    args = (tmp_path, cfg, {source: "java"}, output, "full")
    assert advanced_checks(*args, False)[0]["status"] == "not-run"
    runner.assert_not_called()
    assert advanced_checks(*args, True)[0]["status"] == "error"
    runner.assert_called_once()
    assert not (output / "java-quality/workspace/target").exists()


def test_nested_build_plan(tmp_path):
    """同一工程中的聚合模块去重，独立构建分别要求执行。

    Args:
        tmp_path: 临时混合构建目录。
    """
    for folder in ("backend/core", "app", "other", "app/client"):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
    (tmp_path / "backend/pom.xml").write_text(
        "<project><modules><module>core</module></modules></project>"
    )
    for file in (
        "backend/core/pom.xml",
        "backend/core/Foo.java",
        "other/pom.xml",
        "app/gradlew",
        "app/settings.gradle",
        "app/client/build.gradle.kts",
    ):
        (tmp_path / file).touch()
    cfg = tomllib.loads(draft(tmp_path))
    assert cfg["required"]["deep"] == [
        "java-static",
        "maven-verify",
        "maven-verify-2",
        "gradle-build",
        "gradle-build-2",
    ]
    assert cfg["commands"][0]["argv"][-2] == "./backend/pom.xml"
    assert cfg["commands"][-1]["argv"][0] == "./app/gradlew"
