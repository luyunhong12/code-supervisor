"""测试 Java 门禁的独立证据核对。"""

from unittest.mock import Mock

import pytest

from code_supervisor.java_testing import coverage, mutation
from code_supervisor.tasks import CheckError


def test_java_evidence(tmp_path, monkeypatch):
    """使用可控工具输出验证阈值、漏测、跳过与不完整变异。

    Args:
        tmp_path: 测试报告根目录。
        monkeypatch: 临时替换 Maven 运行入口。
    """
    monkeypatch.setattr(
        "code_supervisor.java_testing.run_maven",
        Mock(return_value=(tmp_path, dict(status="pass"))),
    )
    target = tmp_path / "target"
    folder = target / "surefire-reports"
    folder.mkdir(parents=True)
    source = "src/main/java/demo/A.java"
    args = (tmp_path, {source: "java"}, {}, tmp_path)
    log = tmp_path / "maven.log"
    log.write_text("DependencyConvergence passed")
    with pytest.raises(CheckError, match="Surefire"):
        coverage(*args)
    suite = folder / "TEST-A.xml"
    suite.write_text("<testsuite><testcase><skipped/></testcase></testsuite>")
    with pytest.raises(CheckError, match="跳过"):
        coverage(*args)
    suite.write_text("<testsuite><testcase/></testsuite>")
    jacoco = target / "site/jacoco/jacoco.xml"
    jacoco.parent.mkdir(parents=True)
    jacoco.write_text(
        '<report><package name="demo"><sourcefile name="A.java"><line nr="1" ci="0" mi="2"/></sourcefile></package><counter type="LINE" missed="1" covered="0"/></report>'
    )
    result = coverage(*args)
    assert (
        result["tests"] == 1 and result["coverage"] == 0 and result["status"] == "fail"
    )
    jacoco.write_text(jacoco.read_text().replace('missed="1"', 'missed="2"'))
    with pytest.raises(CheckError, match="JaCoCo"):
        coverage(*args)
    pit = target / "pit-reports/mutations.xml"
    pit.parent.mkdir()
    pit.write_text(
        '<mutations><mutation status="NO_COVERAGE" detected="false"><sourceFile>A.java</sourceFile><mutatedClass>demo.A</mutatedClass><lineNumber>1</lineNumber></mutation></mutations>'
    )
    with pytest.raises(CheckError, match="汇总"):
        mutation(*args)
    log.write_text(">> Generated 1 mutations Killed 0")
    assert mutation(*args)["status"] == "fail"
    pit.write_text(pit.read_text().replace("NO_COVERAGE", "TIMED_OUT"))
    with pytest.raises(CheckError, match="状态"):
        mutation(*args)


def test_jacoco_branch_summary(tmp_path):
    """分支逐行统计不一致时拒绝继续。

    Args:
        tmp_path: 生产源码目录。
    """
    from xml.etree import ElementTree
    from code_supervisor.java.evidence import branch_counts

    report = ElementTree.fromstring(
        '<report><package name="demo"><sourcefile name="A.java"><line nr="1" cb="1" mb="2"/></sourcefile></package><counter type="BRANCH" covered="1" missed="2"/></report>'
    )
    missing = []
    assert branch_counts(report, tmp_path, missing) == (1, 3)
    assert missing[0]["missed"] == 2
    report.find("counter").set("covered", "2")
    with pytest.raises(CheckError, match="分支汇总"):
        branch_counts(report, tmp_path, [])
