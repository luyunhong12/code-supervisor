"""前端质量检查的所有边界测试和协议验证。"""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from code_supervisor import frontend, frontend_quality as quality
from code_supervisor.adapters import validate_settings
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


def test_types_diagnostic_exit_codes(project, monkeypatch):
    """编译器的诊断退出码必须保留可定位问题，而非转为执行错误。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换编译器入口。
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
        for code in [1, 2]:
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


def test_frontend_parameter_error_evidence(project, monkeypatch):
    """参数审查只启用逐参数规则，并保留解析器的原始错误位置。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
    """
    from code_supervisor import parameter_docs

    unparsed = [dict(file="a.js", reason="语法错误")]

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


def test_duplicate_scan_includes_large_unicode_files(project, monkeypatch):
    """重复检查的大小和行数上限严格容纳完整源码，不能漏扫大文件。

    Args:
        project: 独立前端工程。
        monkeypatch: 外部工具报告替换器。
    """
    source = ("// 中文注释\n" * 20000).encode("utf-8")
    (project / "a.js").write_bytes(source)
    deliver(monkeypatch, quality, duplicate_report(project, 0), "jscpd-report.json")
    result = quality.duplicates(
        project, {"a.js": "javascript", "b.js": "javascript"}, {}, project / "out"
    )
    assert result["status"] == "pass"
    config = json.loads((project / "out/jscpd-config.json").read_text())
    assert config["maxSize"].endswith("b")
    assert int(config["maxSize"][:-1]) > len(source)
    assert config["maxLines"] > len(source.splitlines())
