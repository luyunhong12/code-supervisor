"""报告信任边界、精确门槛和配置兼容性的回归契约。"""

from copy import deepcopy
from datetime import date
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from code_supervisor import (
    architecture,
    frontend,
    frontend_quality as quality,
    onboarding,
)
from code_supervisor.adapters import validate_settings
from code_supervisor import cli, config, exceptions, parameter_docs, reporting
from code_supervisor.tasks import CheckError


@pytest.fixture
def project(tmp_path, monkeypatch):
    """创建独立工程并隔离外部工具定位。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
    """
    (tmp_path / "a.js").write_text("export const a = 1;\n" * 5)
    (tmp_path / "b.js").write_text("export const b = 2;\n" * 5)
    (tmp_path / "package-lock.json").write_text("{}")
    (tmp_path / "out").mkdir()
    monkeypatch.setattr(quality, "binary", fake_binary)
    return tmp_path


def fake_binary(*args):
    """返回不会被真实执行的工具入口。

    Args:
        args: 用于本项边界验证的输入参数。
    """
    return ["fixture-tool"]


def deliver(monkeypatch, module, data, filename, status="pass", text=None):
    """在工具边界注入原始报告，保留真实解析和门禁代码。

    Args:
        monkeypatch: 替换外部接口的测试夹具。
        module: 被测试的适配器模块。
        data: 输入的报告或配置数据。
        filename: 外部工具报告名称。
        status: 外部工具返回状态。
        text: 用于本项边界验证的输入参数。
    """

    def execute(argv, root, log, timeout, **kwargs):
        """提供外部工具协议响应。

        Args:
            argv: 外部工具命令参数。
            root: 被检查的项目根目录。
            log: 本轮工具日志路径。
            timeout: 工具超时秒数。
            kwargs: 额外的工具执行参数。
        """
        target = log.parent / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data) if text is None else text)
        return dict(status=status)

    monkeypatch.setattr(module, "execute", execute)


@pytest.mark.parametrize(
    "module,method,filename",
    [
        (quality, "complexity", "complexity.json"),
        (frontend, "frontend_docs", "frontend-docs.json"),
    ],
)
@pytest.mark.parametrize(
    "kind", ["foreign", "duplicate", "missing-rule", "missing-line", "fatal"]
)
def test_lint_report_boundaries(project, monkeypatch, module, method, filename, kind):
    """区分重复与越界报告，保留缺省位置以及解析错误。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        module: 被测试的适配器模块。
        method: 被测试的规则入口。
        filename: 外部工具报告名称。
        kind: 协议数据的边界变体。
    """
    message = dict(message="规则诊断", ruleId="complexity", line=7)
    if kind == "missing-rule":
        message.pop("ruleId")
    if kind == "missing-line":
        message.pop("line")
    if kind == "fatal":
        message["fatal"] = True
    records = [dict(file="a.js", messages=[message])]
    if kind == "foreign":
        records.append(dict(file="outside.js", messages=[]))
    if kind == "duplicate":
        records.append(deepcopy(records[0]))
    deliver(monkeypatch, module, records, filename)
    callback = getattr(module, method)
    if kind in {"foreign", "duplicate"} and module is quality:
        with pytest.raises(CheckError):
            callback(project, {"a.js": "javascript"}, {}, project / "out")
    else:
        result = callback(project, {"a.js": "javascript"}, {}, project / "out")
        if kind in {"foreign", "duplicate"}:
            assert result["status"] == "error"
        else:
            assert result["findings"][0]["line"] == (1 if kind == "missing-line" else 7)
            assert (
                result["findings"][0]["rule"]
                == ("JS-PARSE" if module is quality else "JS-DOC-PARSE")
                if kind == "missing-rule"
                else result["findings"][0]["rule"] == "complexity"
            )
            assert result["status"] == (
                "error"
                if kind == "fatal" or (kind == "missing-rule" and module is quality)
                else "fail"
            )


@pytest.mark.parametrize("callback", [frontend.eslint, frontend.frontend_docs])
@pytest.mark.parametrize("files", [[], ["outside.js"]])
def test_frontend_selection_rejects_empty_or_foreign(project, callback, files):
    """显式空范围和越界范围不能转成无问题结果。

    Args:
        project: 本轮测试的独立工程。
        callback: 被验证的适配器入口。
        files: 本次声明的源码范围。
    """
    result = callback(
        project, {"a.js": "javascript"}, {"files": files}, project / "out"
    )
    assert result["status"] == "error" and "files" in result["reason"]


@pytest.mark.parametrize(
    "message,expected",
    [
        ({"message": "诊断", "ruleId": "x"}, ("x", 1)),
        ({"message": "诊断", "line": 3}, ("ESLINT-PARSE-OR-CONFIG", 3)),
        ({"message": "诊断", "line": 0, "ruleId": None}, ("ESLINT-PARSE-OR-CONFIG", 1)),
    ],
)
def test_eslint_location_protocol(project, monkeypatch, message, expected):
    """无位置或解析诊断必须生成有效位置与可追踪规则标识。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        message: 用于本项边界验证的输入参数。
        expected: 该输入应产生的状态或诊断。
    """
    binary = project / "node_modules/eslint/bin/eslint.js"
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    deliver(
        monkeypatch,
        frontend,
        [dict(filePath=str(project / "a.js"), messages=[message])],
        "eslint.json",
    )
    result = frontend.eslint(project, {"a.js": "javascript"}, {}, project / "out")
    assert result["status"] == "fail"
    issue = result["findings"][0]
    assert (issue["rule"], issue["line"]) == expected


def duplicate_report(project, percentage=5):
    """提供两个完整扫描文件与一处重复的位置证据。

    Args:
        project: 本轮测试的独立工程。
        percentage: 重复代码所占百分比。
    """
    return dict(
        statistics=dict(
            total=dict(percentage=percentage),
            formats={
                "javascript": {
                    "sources": {str(project / "a.js"): {}, str(project / "b.js"): {}}
                }
            },
        ),
        duplicates=[
            dict(
                firstFile=dict(name=str(project / "a.js"), start=2),
                secondFile=dict(name=str(project / "b.js"), start=3),
                lines=5,
            )
        ],
    )


@pytest.mark.parametrize(
    "percentage,expected", [(0, "pass"), (5, "pass"), (5.1, "fail"), (100, "fail")]
)
def test_duplicate_threshold(project, monkeypatch, percentage, expected):
    """允许恰好达到门槛，超出才阻断，零和百分百也是有效度量。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        percentage: 重复代码所占百分比。
        expected: 该输入应产生的状态或诊断。
    """
    deliver(
        monkeypatch, quality, duplicate_report(project, percentage), "jscpd-report.json"
    )
    result = quality.duplicates(
        project, {"a.js": "javascript", "b.js": "javascript"}, {}, project / "out"
    )
    assert result["status"] == expected
    assert result["below_min_lines"] == []
    if expected == "fail":
        assert result["findings"][0]["line"] == 2


@pytest.mark.parametrize(
    "case", ["nan", "low", "high", "missing", "extra", "left", "right", "no-clones"]
)
def test_duplicate_invalid_evidence(project, monkeypatch, case):
    """损坏统计、漏扫和任意一端越界必须拒绝。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        case: 要验证的边界情形。
    """
    data = duplicate_report(project, 6)
    if case in {"nan", "low", "high"}:
        data["statistics"]["total"]["percentage"] = {
            "nan": float("nan"),
            "low": -1,
            "high": 101,
        }[case]
    if case == "missing":
        data["statistics"]["formats"]["javascript"]["sources"].pop(
            str(project / "b.js")
        )
    if case == "extra":
        data["statistics"]["formats"]["javascript"]["sources"][
            str(project / "outside.js")
        ] = {}
    if case in {"left", "right"}:
        data["duplicates"][0]["firstFile" if case == "left" else "secondFile"][
            "name"
        ] = str(project / "outside.js")
    if case == "no-clones":
        data["duplicates"] = []
    deliver(monkeypatch, quality, data, "jscpd-report.json")
    with pytest.raises(CheckError):
        quality.duplicates(
            project, {"a.js": "javascript", "b.js": "javascript"}, {}, project / "out"
        )


@pytest.mark.parametrize("total,covered", [(True, 0), (10, False), (10, 11), (-1, 0)])
def test_coverage_counts_are_real_integers(project, monkeypatch, total, covered):
    """布尔值与范围错误不能冒充覆盖率整数计数。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        total: 报告中的总语句数量。
        covered: 覆盖到的真实语句数量。
    """
    row = {
        key: dict(total=total, covered=covered)
        for key in ("lines", "branches", "functions", "statements")
    }
    deliver(
        monkeypatch,
        quality,
        {str(project / "a.js"): row},
        "coverage/coverage-summary.json",
    )
    with pytest.raises(CheckError):
        quality.coverage(
            project,
            {"a.js": "javascript"},
            {"argv": ["node", "test.js"]},
            project / "out",
        )


@pytest.mark.parametrize("covered,expected", [(80, "pass"), (79, "fail")])
def test_coverage_exact_boundary(project, monkeypatch, covered, expected):
    """真实计数恰好达到门槛时通过，未达到时报告首行定位。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        covered: 覆盖到的真实语句数量。
        expected: 该输入应产生的状态或诊断。
    """
    row = {
        key: dict(total=100, covered=covered)
        for key in ("lines", "branches", "functions", "statements")
    }
    deliver(
        monkeypatch,
        quality,
        {str(project / "a.js"): row},
        "coverage/coverage-summary.json",
    )
    result = quality.coverage(
        project, {"a.js": "javascript"}, {"argv": ["node", "test.js"]}, project / "out"
    )
    assert result["status"] == expected
    assert all(issue["line"] == 1 for issue in result["findings"])


@pytest.mark.parametrize("kind", ["version", "vulnerabilities", "metadata", "boundary"])
def test_audit_schema_and_severity(project, monkeypatch, kind):
    """不同协议错误独立拒绝，等于严重级别门槛也必须报告。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        kind: 协议数据的边界变体。
    """
    data = dict(
        auditReportVersion=2,
        metadata={},
        vulnerabilities={"x": dict(severity="moderate", range="*")},
    )
    if kind == "version":
        data["auditReportVersion"] = 1
    if kind == "vulnerabilities":
        data["vulnerabilities"] = []
    if kind == "metadata":
        data.pop("metadata")
    deliver(monkeypatch, quality, data, "npm-audit.json")
    if kind != "boundary":
        with pytest.raises(CheckError):
            quality.vulnerabilities(project, {}, {}, project / "out")
    else:
        result = quality.vulnerabilities(project, {}, {}, project / "out")
        assert result["status"] == "fail" and result["findings"][0]["line"] == 1


@pytest.mark.parametrize(
    "statuses,minimum,expected,score",
    [
        (["Killed", "Survived"], 50, "pass", 50),
        (["Killed", "Survived"], 51, "fail", 50),
        (["Timeout", "Survived"], 50, "pass", 50),
        (["Killed", "Killed", "Survived", "NoCoverage"], 50, "pass", 50),
        (["Killed", "RuntimeError"], 0, "error", None),
        (["Killed", "Ignored"], 0, "error", None),
    ],
)
def test_mutation_population_and_boundary(
    project, monkeypatch, statuses, minimum, expected, score
):
    """混合状态必须使用完整分母，错误项即使有已杀死项也不能通过。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        statuses: 同一报告中的混合变异状态。
        minimum: 要求达到的变异分数下限。
        expected: 该输入应产生的状态或诊断。
        score: 从完整分母计算的预期分数。
    """
    data = {
        "files": {
            "a.js": dict(
                source=(project / "a.js").read_text(),
                mutants=[
                    dict(
                        status=s,
                        mutatorName="Arithmetic",
                        location={"start": {"line": 4}},
                    )
                    for s in statuses
                ],
            )
        }
    }
    deliver(monkeypatch, quality, data, "mutation.json")
    options = dict(inputs=["a.js"], argv=["node", "test.js"], minimum=minimum)
    if expected == "error":
        with pytest.raises(CheckError):
            quality.mutation(project, {"a.js": "javascript"}, options, project / "out")
    else:
        result = quality.mutation(
            project, {"a.js": "javascript"}, options, project / "out"
        )
        assert result["status"] == expected and result["metrics"]["score"] == score
        assert result["metrics"]["counts"] == {
            s: statuses.count(s) for s in set(statuses)
        }


def test_mutation_missing_report_file(project, monkeypatch):
    """变异报告必须保留声明范围中的每个文件。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
    """
    deliver(monkeypatch, quality, {"files": {}}, "mutation.json")
    with pytest.raises(CheckError, match="a.js"):
        quality.mutation(
            project,
            {"a.js": "javascript"},
            dict(inputs=["a.js"], argv=["node", "test.js"]),
            project / "out",
        )


@pytest.mark.parametrize(
    "options",
    [
        {"complexity": 1},
        {"max_depth": 1},
        {"max_params": 1},
        {"max_statements": 1},
        {"max_lines": 1},
        {"max_callbacks": 1},
    ],
)
def test_minimum_complexity_limit(options):
    """最严格的正整数复杂度配置仍是合法配置。

    Args:
        options: 调用方提供的检查设置。
    """
    validate_settings({"js-complexity": options})


@pytest.mark.parametrize("value", [0, 100])
def test_percentage_endpoints(value):
    """百分比两个闭区间端点都可配置。

    Args:
        value: 需要核对的边界值。
    """
    validate_settings({"js-duplicates": {"maximum": value}})


@pytest.mark.parametrize(
    "name,key,value",
    [
        ("js-duplicates", "maximum", float("nan")),
        ("js-types", "config", ""),
        ("js-types", "config", 1),
        ("js-dependencies", "architecture", ""),
        ("js-dependencies", "architecture", 1),
    ],
)
def test_invalid_frontend_options(name, key, value):
    """非有限门槛和空或错误类型的路径必须在执行前拒绝。

    Args:
        name: 用于本项边界验证的输入参数。
        key: 用于本项边界验证的输入参数。
        value: 需要核对的边界值。
    """
    with pytest.raises(ValueError):
        validate_settings({name: {key: value}})


def minimal_policy():
    """创建最小的有效模块登记。"""
    return dict(
        version=1,
        layers=[dict(id="base", description="基础层", allow=[], external=[])],
        modules=[dict(path="a.js", layer="base", responsibility="领域逻辑")],
    )


@pytest.mark.parametrize(
    "case",
    [
        "root",
        "layers-type",
        "layers-empty",
        "modules-type",
        "modules-empty",
        "layer-type",
        "layer-keys",
        "id-type",
        "id-empty",
        "allow-type",
        "allow-number",
        "allow-empty",
        "module-type",
        "module-keys",
        "module-empty",
        "backslash",
        "normalized",
        "duplicate",
        "unknown-layer",
    ],
)
def test_architecture_schema_boundary(tmp_path, case):
    """架构数据格式错误不能降格成一般异常或悄然接受。

    Args:
        tmp_path: 独立工程目录。
        case: 要验证的边界情形。
    """
    data = minimal_policy()
    if case == "root":
        data = []
    elif case == "layers-type":
        data["layers"] = "x"
    elif case == "layers-empty":
        data["layers"] = []
    elif case == "modules-type":
        data["modules"] = "x"
    elif case == "modules-empty":
        data["modules"] = []
    elif case == "layer-type":
        data["layers"] = [None]
    elif case == "layer-keys":
        data["layers"][0]["extra"] = 1
    elif case == "id-type":
        data["layers"][0]["id"] = 1
    elif case == "id-empty":
        data["layers"][0]["id"] = " "
    elif case == "allow-type":
        data["layers"][0]["allow"] = "base"
    elif case == "allow-number":
        data["layers"][0]["allow"] = [1]
    elif case == "allow-empty":
        data["layers"][0]["allow"] = [""]
    elif case == "module-type":
        data["modules"] = [None]
    elif case == "module-keys":
        data["modules"][0]["extra"] = 1
    elif case == "module-empty":
        data["modules"][0]["responsibility"] = " "
    elif case == "backslash":
        data["modules"][0]["path"] = "a\\b.js"
    elif case == "normalized":
        data["modules"][0]["path"] = "./a.js"
    elif case == "duplicate":
        data["modules"] *= 2
    elif case == "unknown-layer":
        data["modules"][0]["layer"] = "unknown"
    (tmp_path / "arch.json").write_text(json.dumps(data))
    with pytest.raises(CheckError):
        architecture.load_architecture(tmp_path, "arch.json")


@pytest.mark.parametrize(
    "case",
    [
        "unclassified",
        "unscanned",
        "npm",
        "node-modules",
        "unresolved",
        "unregistered-target",
    ],
)
def test_architecture_diagnostic_evidence(tmp_path, case):
    """模块分类和单条边都保留首行位置及未登记目标信息。

    Args:
        tmp_path: 独立工程目录。
        case: 要验证的边界情形。
    """
    spec = minimal_policy()
    names = ["a.js"]
    dep = dict(module="pkg", resolved="vendor/pkg.js")
    nodes = []
    if case == "unclassified":
        names.append("b.js")
    elif case == "unscanned":
        spec["modules"].append(
            dict(path="b.js", layer="base", responsibility="另一模块")
        )
    else:
        if case == "npm":
            dep["dependencyTypes"] = ["npm"]
        if case == "node-modules":
            dep["resolved"] = "node_modules/pkg/index.js"
        if case == "unresolved":
            dep["couldNotResolve"] = True
        if case == "unregistered-target":
            dep.update(module="./b.js", resolved="b.js")
        nodes = [dict(source="a.js", dependencies=[dep])]
    issues, evidence = architecture.architecture_findings(
        tmp_path, names, dict(modules=nodes), spec
    )
    assert issues and all(item["line"] == 1 for item in issues)
    if case == "unregistered-target":
        assert "未登记模块" in issues[0]["message"]
    elif case in {"npm", "node-modules", "unresolved"}:
        assert (
            issues[0]["rule"] == "ARCH-EXTERNAL"
            and evidence["edges"][0]["target"] == "pkg"
        )


@pytest.mark.parametrize("value", ["", 1])
def test_exception_config_boundary(tmp_path, value):
    """例外配置必须指向存在的工程内文件。

    Args:
        tmp_path: 独立工程目录。
        value: 需要核对的边界值。
    """
    path = tmp_path / "supervisor.toml"
    path.write_text("version=1\nexceptions=" + json.dumps(value) + "\n")
    with pytest.raises(ValueError):
        config.load(tmp_path, path)


def test_missing_exception_file(tmp_path):
    """缺失例外文件不能作为空例外列表使用。

    Args:
        tmp_path: 独立工程目录。
    """
    path = tmp_path / "supervisor.toml"
    path.write_text('version=1\nexceptions="missing.json"\n')
    with pytest.raises(ValueError, match="不存在"):
        config.load(tmp_path, path)


def test_real_exception_cli(tmp_path, monkeypatch, capsys):
    """从真实报告登记例外，重新执行后只改变门禁，不删除诊断。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
        capsys: 捕获终端输出。
    """
    (tmp_path / "a.py").write_text(
        '"""测试模块。"""\ndef missing(value):\n    return value\n'
    )
    cfg = tmp_path / "supervisor.toml"
    cfg.write_text('version=1\nchecks=["python-docs"]\n')
    monkeypatch.setattr("sys.argv", ["supervisor", "check", str(tmp_path)])
    assert cli.main() == 1
    report = max(
        (tmp_path / ".generated/supervisor").glob("*/report.json"), key=report_time
    )
    issue = json.loads(report.read_text())["results"][0]["findings"][0]
    entry = dict(
        id="EX-1",
        check="python-docs",
        fingerprint=issue["fingerprint"],
        owner="团队",
        reason="契约迁移",
        expires="2099-01-01",
    )
    (tmp_path / "exceptions.json").write_text(
        json.dumps(dict(version=1, exceptions=[entry]))
    )
    cfg.write_text(cfg.read_text() + 'exceptions="exceptions.json"\n')
    assert cli.main() == 0
    report = max(
        (tmp_path / ".generated/supervisor").glob("*/report.json"), key=report_time
    )
    data = json.loads(report.read_text())
    assert (
        data["results"][0]["status"] == "fail"
        and data["results"][0]["gate_status"] == "pass"
    )
    assert "exceptions.json" in data["policy_hashes"]
    assert "例外已精确匹配" in (report.parent / "report.txt").read_text()


def test_fingerprint_unicode_compatibility():
    """既有 UTF-8 规范指纹不能随 JSON 显示模式改变。"""
    issue = dict(file="组件.js", line=2, rule="DOC", message="缺少说明")
    expected = hashlib.sha256(
        '["frontend-docs", "组件.js", 2, "DOC", "缺少说明"]'.encode()
    ).hexdigest()
    assert exceptions.fingerprint("frontend-docs", issue) == expected


@pytest.mark.parametrize("side", ["before", "after"])
def test_one_old_report_cannot_confirm_fix(side):
    """仅一侧缺策略证据也不能宣称修复已确认。

    Args:
        side: 用于本项边界验证的输入参数。
    """
    before = dict(
        root="/p",
        files={"a": "javascript"},
        config_sha256="x",
        policy_hashes={},
        source_unchanged=True,
        results=[
            dict(
                id="eslint",
                status="fail",
                findings=[dict(file="a", line=1, rule="x", message="x")],
            )
        ],
    )
    after = deepcopy(before)
    after["results"][0].update(status="pass", findings=[])
    (before if side == "before" else after).pop("policy_hashes")
    result = reporting.compare_reports(before, after)
    assert result["policy_unknown"] and result["unverified"] and not result["resolved"]


def test_check_option_change_invalidates_resolution():
    """外部适配器的实际选项变化也会改变比较范围。"""
    before = dict(
        root="/p",
        files={"a": "javascript"},
        config_sha256="x",
        policy_hashes={},
        source_unchanged=True,
        results=[
            dict(
                id="eslint",
                status="fail",
                configured_options={"a": 1},
                findings=[dict(file="a", line=1, rule="x", message="x")],
            )
        ],
    )
    after = deepcopy(before)
    after["results"][0].update(status="pass", configured_options={"a": 2}, findings=[])
    assert reporting.compare_reports(before, after)["unverified"]


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), "5", None])
def test_nonfinite_percentage_rejected(value):
    """正负无穷不能作为百分比门槛。

    Args:
        value: 需要核对的边界值。
    """
    with pytest.raises(ValueError, match="0 到 100"):
        validate_settings({"js-duplicates": {"maximum": value}})


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), "5", None])
def test_nonfinite_duplicate_measurement(project, monkeypatch, value):
    """工具返回的无穷度量也必须被拒绝。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        value: 需要核对的边界值。
    """
    deliver(monkeypatch, quality, duplicate_report(project, value), "jscpd-report.json")
    with pytest.raises(CheckError):
        quality.duplicates(
            project, {"a.js": "javascript", "b.js": "javascript"}, {}, project / "out"
        )


@pytest.mark.parametrize(
    "case",
    [
        "extra-root",
        "layers-empty",
        "modules-object",
        "external-type",
        "external-empty",
        "external-duplicate",
    ],
)
def test_architecture_reports_first_invalid_boundary(tmp_path, case):
    """层级格式错误应给出正确边界诊断，不能依靠后续随机异常拒绝。

    Args:
        tmp_path: 独立工程目录。
        case: 要验证的边界情形。
    """
    data = minimal_policy()
    if case == "extra-root":
        data["extra"] = 0
    if case == "layers-empty":
        data["layers"] = []
    if case == "modules-object":
        data["modules"] = {"path": "a.js"}
    if case == "external-type":
        data["layers"][0]["external"] = [1]
    if case == "external-empty":
        data["layers"][0]["external"] = [""]
    if case == "external-duplicate":
        data["layers"][0]["external"] = ["pkg", "pkg"]
    (tmp_path / "arch.json").write_text(json.dumps(data))
    message = (
        "architecture 须包含"
        if case == "extra-root"
        else "非空数组" if case in {"layers-empty", "modules-object"} else "字符串数组"
    )
    with pytest.raises(CheckError, match=message):
        architecture.load_architecture(tmp_path, "arch.json")


def test_scope_and_snapshot_gate_without_old_findings(tmp_path, monkeypatch):
    """无旧诊断时也不能忽略独立的规则变化或无效快照。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
    """
    base = dict(
        root="/p",
        files={"a": "javascript"},
        config_sha256="x",
        policy_hashes={},
        source_unchanged=True,
        exit_code=0,
        results=[dict(id="eslint", status="pass", findings=[])],
    )
    for key, value in [("config_sha256", "changed"), ("source_unchanged", False)]:
        before = deepcopy(base)
        after = deepcopy(base)
        after[key] = value
        paths = [tmp_path / "before.json", tmp_path / "after.json"]
        for path, data in zip(paths, [before, after]):
            path.write_text(json.dumps(data))
        monkeypatch.setattr(
            "sys.argv", ["supervisor", "compare", *map(str, paths), "--fail-on-new"]
        )
        assert cli.main() == 2


def test_unverified_only_gate(tmp_path, monkeypatch):
    """较轻模式未执行旧问题对应检查时，不能把无新增误当可验证。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
    """
    before = dict(
        root="/p",
        files={"a": "javascript"},
        config_sha256="x",
        policy_hashes={},
        source_unchanged=True,
        exit_code=1,
        results=[
            dict(
                id="eslint",
                status="fail",
                findings=[dict(file="a", line=1, rule="x", message="x")],
            )
        ],
    )
    after = deepcopy(before)
    after["exit_code"] = 0
    after["results"][0].update(status="not-run", selected=False, findings=[])
    paths = [tmp_path / "before.json", tmp_path / "after.json"]
    for path, data in zip(paths, [before, after]):
        path.write_text(json.dumps(data))
    monkeypatch.setattr(
        "sys.argv", ["supervisor", "compare", *map(str, paths), "--fail-on-new"]
    )
    assert cli.main() == 2


@pytest.mark.parametrize("language,plugin", [("auto", "vue"), ("react", "react")])
def test_cli_framework_detection_and_override(tmp_path, monkeypatch, language, plugin):
    """CLI 自动识别框架并尊重显式覆盖选择。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
        language: 用于本项边界验证的输入参数。
        plugin: 用于本项边界验证的输入参数。
    """
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"vue": "3"}}))
    monkeypatch.setattr(
        "sys.argv", ["supervisor", "init", str(tmp_path), "--language", language]
    )
    assert cli.main() == 0
    assert "eslint-plugin-" + plugin in (tmp_path / "eslint.config.mjs").read_text()
    assert "frontend-docs" in (tmp_path / "supervisor.toml").read_text()


def test_unicode_install_and_doctor_output(tmp_path, capsys):
    """终端计划和环境诊断应直接呈现中文工程名与错误路径。

    Args:
        tmp_path: 独立工程目录。
        capsys: 捕获终端输出。
    """
    project = tmp_path / "中文工程"
    project.mkdir()
    (project / "package.json").write_text("{}")
    onboarding.setup_frontend(project, "javascript")
    assert "中文工程" in capsys.readouterr().out
    onboarding.frontend_doctor(project, "javascript")
    assert "中文工程" in capsys.readouterr().out


@pytest.mark.parametrize(
    "metadata", [{"name": "not-eslint", "version": "9"}, {"name": "eslint"}]
)
def test_doctor_does_not_trust_mismatched_package(tmp_path, capsys, metadata):
    """有文件但身份或版本不完整的包不能视为安装就绪。

    Args:
        tmp_path: 独立工程目录。
        capsys: 捕获终端输出。
        metadata: 本地包清单的内容。
    """
    p = tmp_path / "node_modules/eslint/package.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(metadata))
    onboarding.frontend_doctor(tmp_path, "javascript")
    row = next(r for r in json.loads(capsys.readouterr().out) if r["tool"] == "eslint")
    assert row["available"] is False


def exception_entry():
    """构造一条完整的精确诊断例外。"""
    issue = dict(file="a", line=1, rule="DOC", message="说明")
    entry = dict(
        id="EX",
        check="python-docs",
        fingerprint=exceptions.fingerprint("python-docs", issue),
        owner="团队",
        reason="迁移",
        expires="2027-01-01",
    )
    return issue, entry


@pytest.mark.parametrize(
    "kind", ["type", "blank", "duplicate-id", "duplicate-fingerprint", "expiry"]
)
def test_exception_independent_constraints(tmp_path, kind):
    """身份、字段和时钟约束分别生效，并说明具体失效原因。

    Args:
        tmp_path: 独立工程目录。
        kind: 协议数据的边界变体。
    """
    issue, entry = exception_entry()
    items = [entry]
    if kind == "type":
        entry["owner"] = 1
    if kind == "blank":
        entry["owner"] = " "
    if kind == "duplicate-id":
        items.append(dict(entry, fingerprint="other"))
    if kind == "duplicate-fingerprint":
        items.append(dict(entry, id="other"))
    p = tmp_path / "exceptions.json"
    p.write_text(json.dumps(dict(version=1, exceptions=items)))
    rows = [dict(id="python-docs", status="fail", findings=[issue])]
    if kind == "expiry":
        exceptions.apply_exceptions(rows, p, date(2027, 1, 2))
        assert "到期" in rows[-1]["reason"] and cli.outcome(rows) == 1
    else:
        with pytest.raises(ValueError):
            exceptions.apply_exceptions(rows, p, date(2026, 1, 1))


@pytest.mark.parametrize("unparsed", [None, [dict(file="a.js", reason="语法错误")]])
def test_frontend_parameter_error_evidence(project, monkeypatch, unparsed):
    """参数审查只启用逐参数规则，并保留解析器的原始错误位置。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        unparsed: 用于本项边界验证的输入参数。
    """

    def check(root, files, options, output):
        """检查传递给前端规则的参数模式。

        Args:
            root: 被检查的项目根目录。
            files: 本次声明的源码范围。
            options: 调用方提供的检查设置。
            output: 独立报告目录。
        """
        assert options["parameters_only"] is True
        return dict(status="error", unparsed=unparsed, reason="执行失败")

    monkeypatch.setattr(frontend, "frontend_docs", check)
    result = parameter_docs.parameter_docs(
        project, {"a.js": "javascript"}, {"paths": []}, project / "out"
    )
    assert result["status"] == "error"
    assert result["unparsed"] == (unparsed or [dict(file="", reason="执行失败")])


def test_docs_default_checks_file_header(project, monkeypatch):
    """独立文档检查默认包含文件和组件契约，不降格为仅参数检查。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
    """

    def run(argv, root, log, timeout):
        """模拟读取正式的文档模式协议。

        Args:
            argv: 外部工具命令参数。
            root: 被检查的项目根目录。
            log: 本轮工具日志路径。
            timeout: 工具超时秒数。
        """
        manifest = json.loads(Path(argv[-2]).read_text())
        assert manifest["parametersOnly"] is False
        Path(argv[-1]).write_text('[{"file":"a.js","messages":[]}]')
        return dict(status="pass")

    monkeypatch.setattr(frontend, "execute", run)
    assert (
        frontend.frontend_docs(project, {"a.js": "javascript"}, {}, project / "out")[
            "status"
        ]
        == "pass"
    )


@pytest.mark.parametrize(
    "mode", ["config-error", "disabled", "missing", "silent-fail", "pass"]
)
def test_types_report_contract(project, monkeypatch, mode):
    """类型检查保留配置诊断、禁用指令和漏扫证据。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        mode: 用于本项边界验证的输入参数。
    """
    text = str(project / "a.js") + "\n"
    if mode == "config-error":
        text += "error TS5055: 配置错误\n"
    if mode == "disabled":
        (project / "a.js").write_text("// @ts-nocheck\nexport const a = 1;\n")
    if mode == "missing":
        text = ""
    deliver(
        monkeypatch,
        quality,
        None,
        "types.log",
        status="fail" if mode in {"silent-fail", "config-error"} else "pass",
        text=text,
    )
    if mode in {"missing", "silent-fail"}:
        with pytest.raises(CheckError):
            quality.types(project, {"a.js": "javascript"}, {}, project / "out")
    else:
        result = quality.types(project, {"a.js": "javascript"}, {}, project / "out")
        assert result["status"] == ("pass" if mode == "pass" else "fail")
        if mode != "pass":
            assert result["findings"][0]["line"] == 1


@pytest.mark.parametrize("mode", ["missing", "violation", "silent-fail"])
def test_dependency_evidence(project, monkeypatch, mode):
    """依赖失败必须有可定位的证据，缺少任何文件都不能放行。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        mode: 用于本项边界验证的输入参数。
    """
    data = dict(
        modules=[] if mode == "missing" else [dict(source="a.js", dependencies=[])],
        summary=dict(
            violations=(
                []
                if mode != "violation"
                else [
                    dict(rule={"name": "no-circular"}, **{"from": "a.js", "to": "a.js"})
                ]
            )
        ),
    )
    deliver(
        monkeypatch,
        quality,
        data,
        "dependencies.json",
        status="fail" if mode == "silent-fail" else "pass",
    )
    if mode in {"missing", "silent-fail"}:
        with pytest.raises(CheckError):
            quality.dependencies(project, {"a.js": "javascript"}, {}, project / "out")
    else:
        result = quality.dependencies(
            project, {"a.js": "javascript"}, {}, project / "out"
        )
        assert result["status"] == "fail" and result["findings"][0]["line"] == 1


def test_mutation_vitest_configuration(project, monkeypatch):
    """Vitest 变异在输入副本加载配置，且每轮执行独立证据。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
    """
    (project / "vitest.config.mjs").write_text("export default {};")
    symlink = Path.symlink_to

    def directory_link(path, target, target_is_directory=False):
        """验证跨平台目录链接语义，同时创建真实链接。

        Args:
            path: 链接位置。
            target: 依赖目录。
            target_is_directory: Windows 创建目录链接所需的标志。
        """
        assert target_is_directory is True
        return symlink(path, target, target_is_directory=target_is_directory)

    monkeypatch.setattr(Path, "symlink_to", directory_link)

    def run(argv, root, log, timeout):
        """读取 Stryker 协议并返回有效的单个变异。

        Args:
            argv: 外部工具命令参数。
            root: 被检查的项目根目录。
            log: 本轮工具日志路径。
            timeout: 工具超时秒数。
        """
        cfg = json.loads(Path(argv[-1]).read_text())
        assert cfg["vitest"]["configFile"] == str(root / "vitest.config.mjs")
        assert cfg["plugins"] == [
            str(
                project
                / "node_modules/@stryker-mutator/vitest-runner/dist/src/index.js"
            )
        ]
        assert cfg["incremental"] is False and cfg["cleanTempDir"] is True
        assert (root / "node_modules").is_dir() or (root / "node_modules").is_symlink()
        Path(cfg["jsonReporter"]["fileName"]).write_text(
            json.dumps(
                {
                    "files": {
                        "a.js": dict(
                            source=(project / "a.js").read_text(),
                            mutants=[dict(status="Killed")],
                        )
                    }
                }
            )
        )
        return dict(status="pass")

    monkeypatch.setattr(quality, "execute", run)
    result = quality.mutation(
        project,
        {"a.js": "javascript"},
        dict(
            inputs=["a.js", "vitest.config.mjs"],
            runner="vitest",
            config="vitest.config.mjs",
        ),
        project / "out",
    )
    assert result["status"] == "pass"


def test_install_security_overrides_preserve_project(tmp_path, monkeypatch, capsys):
    """安全修复计划可审查，安装保留原项目字段和不冲突的覆盖规则。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
        capsys: 捕获终端输出。
    """
    manifest = tmp_path / "package.json"
    manifest.write_text(json.dumps(dict(name="中文工程", overrides={"other": "1.0.0"})))
    original = manifest.read_bytes()
    assert onboarding.setup_frontend(tmp_path, "javascript") == 0
    assert manifest.read_bytes() == original
    plan = json.loads(capsys.readouterr().out)
    assert plan["overrides"]["minimatch@>=7 <11.0.8"] == "11.0.10"

    def run(command, **kwargs):
        """安装开始前修复策略必须已写入 npm 清单。

        Args:
            command: 用于本项边界验证的输入参数。
            kwargs: 额外的工具执行参数。
        """
        data = json.loads(manifest.read_text())
        assert data["overrides"]["other"] == "1.0.0"
        assert data["overrides"]["glob@>=9 <14.0.6"] == "14.0.6"
        assert "中文工程" in manifest.read_text()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(onboarding.subprocess, "run", run)
    assert onboarding.setup_frontend(tmp_path, "javascript", True) == 0


@pytest.mark.parametrize("overrides", [[], {"glob@>=9 <14.0.6": "13.0.0"}])
def test_install_refuses_conflicting_override(tmp_path, overrides):
    """已有安全覆盖规则不被静默改写。

    Args:
        tmp_path: 独立工程目录。
        overrides: 用户原有的 npm 覆盖规则。
    """
    path = tmp_path / "package.json"
    path.write_text(json.dumps(dict(overrides=overrides)))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        onboarding.setup_frontend(tmp_path, "javascript", True)
    assert path.read_bytes() == before


def report_time(path):
    """读取报告生成时间，用于选择最新一次 CLI 结果。

    Args:
        path: 需要读取的报告路径。
    """
    return path.stat().st_mtime_ns


@pytest.mark.parametrize("code", [1, 2])
def test_types_diagnostic_exit_codes(project, monkeypatch, code):
    """编译器的诊断退出码必须保留可定位问题，而非转为执行错误。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换编译器入口。
        code: 编译器报告诊断时的退出码。
    """
    import sys

    def compiler(root, package, entry):
        """产生真实子进程退出码与编译器文本协议。

        Args:
            root: 工程根目录。
            package: 工具包名称。
            entry: 工具入口。
        """
        message = (
            str(root / "a.js")
            + "(3,7): error TS2322: invalid type\n"
            + str(root / "a.js")
        )
        return [
            sys.executable,
            "-c",
            "import sys; print(" + repr(message) + "); sys.exit(" + str(code) + ")",
        ]

    monkeypatch.setattr(quality, "binary", compiler)
    result = quality.types(project, {"a.js": "javascript"}, {}, project / "out")
    assert result["status"] == "fail"
    assert result["findings"][0]["file"] == "a.js"
    assert result["findings"][0]["line"] == 3
