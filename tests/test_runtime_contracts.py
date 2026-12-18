"""验证真实动态加载、独立业务场景及不可伪装的证据边界。"""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from code_supervisor import runtime_contracts as runtime
from code_supervisor.adapters import advanced_checks, validate_settings
from code_supervisor.config import load
from code_supervisor.tasks import CheckError


@pytest.fixture
def project(tmp_path):
    """构造有明确分类的两个运行时模块。

    Args:
        tmp_path: 独立工程目录。
    """
    (tmp_path / "src").mkdir()
    (tmp_path / "src/main.mjs").write_text(
        'await import("./" + process.argv[2] + ".mjs");\n'
    )
    (tmp_path / "src/plugin.mjs").write_text("export const value=1;\n")
    policy = dict(
        version=1,
        layers=[dict(id="app", description="业务模块。", allow=["app"], external=[])],
        modules=[
            dict(path=n, layer="app", responsibility="演示模块。")
            for n in ["src/main.mjs", "src/plugin.mjs"]
        ],
    )
    (tmp_path / "architecture.json").write_text(json.dumps(policy))
    (tmp_path / "out").mkdir(exist_ok=True)
    return tmp_path


def runtime_options():
    """提供明确场景和隔离输入，不依赖默认猜测。"""
    return dict(
        inputs=["src"],
        architecture="architecture.json",
        scenarios={"load-plugin": ["src/main.mjs", "plugin"]},
    )


def files():
    """返回本次应观察到的两个模块。"""
    return {"src/main.mjs": "javascript", "src/plugin.mjs": "javascript"}


def test_real_dynamic_import_and_commonjs_main(project):
    """计算型 import 与 CommonJS 主模块语义均保持真实执行。

    Args:
        project: 独立工程目录。
    """
    result = runtime.runtime_dependencies(
        project, files(), runtime_options(), project / "out"
    )
    assert result["status"] == "pass" and result["observed"] == sorted(files())
    records = json.loads(Path(result["evidence"]).read_text())
    assert records[0]["architecture"]["edges"][0]["target"] == "src/plugin.mjs"
    (project / "src/main.mjs").unlink()
    (project / "src/main.cjs").write_text(
        'if (require.main === module) require("./plugin.cjs"); else throw Error("not main");'
    )
    (project / "src/plugin.mjs").rename(project / "src/plugin.cjs")
    (project / "src/plugin.cjs").write_text("module.exports=1;")
    policy = json.loads((project / "architecture.json").read_text())
    for m in policy["modules"]:
        m["path"] = m["path"].replace(".mjs", ".cjs")
    (project / "architecture.json").write_text(json.dumps(policy))
    options = runtime_options()
    options["scenarios"] = {"commonjs": ["src/main.cjs"]}
    out = project / "cjs"
    out.mkdir()
    assert (
        runtime.runtime_dependencies(
            project,
            {n.replace(".mjs", ".cjs"): "javascript" for n in files()},
            options,
            out,
        )["status"]
        == "pass"
    )


@pytest.mark.parametrize(
    "case",
    ["forbidden", "external", "unobserved", "subprocess", "failure", "missing-input"],
)
def test_runtime_real_failure_boundaries(project, case):
    """非法跨层、未执行模块和未跟踪进程不能成为完整通过。

    Args:
        project: 独立工程目录。
        case: 要验证的运行边界。
    """
    options = runtime_options()
    if case == "forbidden":
        policy = json.loads((project / "architecture.json").read_text())
        policy["layers"][0]["allow"] = []
        (project / "architecture.json").write_text(json.dumps(policy))
    if case == "external":
        with (project / "src/main.mjs").open("a") as f:
            f.write('await import("node:fs");')
    if case == "unobserved":
        (project / "src/main.mjs").write_text("export const value=1;")
    if case == "subprocess":
        (project / "src/main.mjs").write_text('await import("node:child_process");')
    if case == "failure":
        (project / "src/main.mjs").write_text('throw Error("failed");')
    if case == "missing-input":
        options["inputs"] = ["src/main.mjs"]
    if case in {"forbidden", "external"}:
        result = runtime.runtime_dependencies(
            project, files(), options, project / "out"
        )
        assert result["status"] == "fail"
        assert any(
            r["rule"] == ("ARCH-BOUNDARY" if case == "forbidden" else "ARCH-EXTERNAL")
            for r in result["findings"]
        )
    else:
        with pytest.raises(CheckError):
            runtime.runtime_dependencies(project, files(), options, project / "out")


def runtime_report(monkeypatch, change):
    """在外部采集器边界注入可控制的协议证据。

    Args:
        monkeypatch: 替换命令执行器。
        change: 修改标准报告的回调。
    """

    def run(command, work, output, label, timeout):
        """生成与本次命令关联的外部报告。

        Args:
            command: 含报告位置和本次标识的命令。
            work: 副本目录。
            output: 证据目录。
            label: 执行标签。
            timeout: 超时秒数。
        """
        report, scenario, nonce = command[1:]
        data = dict(
            version=1,
            scenario=scenario,
            run_id=nonce,
            modules=list(files()),
            edges=[
                dict(source="src/main.mjs", target="src/plugin.mjs", external=False)
            ],
            unsupported=[],
        )
        change(data, work)
        Path(report).write_text(json.dumps(data))
        return output / "runtime.log", 0

    monkeypatch.setattr(runtime, "run", run)


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "empty",
        "duplicate-module",
        "missing-target",
        "extra-field",
        "version",
        "scenario",
        "nonce",
        "unsupported",
        "edge-shape",
        "edge-type",
        "edge-source",
        "edge-empty",
        "duplicate-edge",
        "false-external",
        "absolute",
        "outside",
    ],
)
def test_runtime_report_protocol(project, monkeypatch, case):
    """外部采集器必须提供新鲜、完整、规范且无重复的图证据。

    Args:
        project: 独立工程目录。
        monkeypatch: 替换外部命令执行。
        case: 协议边界。
    """

    def change(data, work):
        """改动单个协议边界。

        Args:
            data: 完整报告。
            work: 副本目录。
        """
        if case == "empty":
            data["modules"] = []
        if case == "duplicate-module":
            data["modules"] *= 2
        if case == "missing-target":
            data["modules"].pop()
        if case == "extra-field":
            data["extra"] = 1
        if case == "version":
            data["version"] = True
        if case == "scenario":
            data["scenario"] = "old"
        if case == "nonce":
            data["run_id"] = "old"
        if case == "unsupported":
            data["unsupported"] = ["browser"]
        if case == "edge-shape":
            data["edges"][0]["extra"] = 1
        if case == "edge-type":
            data["edges"][0]["external"] = 0
        if case == "edge-source":
            data["edges"][0]["source"] = "missing.mjs"
        if case == "edge-empty":
            data["edges"][0]["target"] = ""
        if case == "false-external":
            data["edges"][0]["external"] = True
        if case == "duplicate-edge":
            data["edges"] *= 2
        if case == "absolute":
            data["modules"][0] = str(work / "src/main.mjs")
        if case == "outside":
            data["modules"][0] = "../missing.mjs"

    runtime_report(monkeypatch, change)
    options = runtime_options()
    options.update(
        runner="report",
        scenarios={"sample": ["collector", "{report}", "{scenario}", "{run_id}"]},
    )
    if case == "valid":
        assert (
            runtime.runtime_dependencies(project, files(), options, project / "out")[
                "status"
            ]
            == "pass"
        )
    else:
        with pytest.raises((CheckError, ValueError)):
            runtime.runtime_dependencies(project, files(), options, project / "out")


@pytest.fixture
def business(tmp_path):
    """提供每个用例独立执行的库存输出程序与边界契约。

    Args:
        tmp_path: 独立工程目录。
    """
    (tmp_path / "runner.py").write_text(
        'import json,sys\nfrom pathlib import Path\nr=json.loads(Path(sys.argv[1]).read_text())\nassert r["version"] == 1\nassert not Path("state").exists()\nPath("state").write_text("used")\njson.dump(dict(version=1,case=r["case"],run_id=r["run_id"],observations={"stock":r["input"]}),open(sys.argv[2],"w"))\n'
    )
    policy = dict(
        version=1,
        cases=[
            dict(
                id="empty",
                description="库存为零仍为合法状态。",
                input=0,
                assertions=[
                    dict(path="/stock", operator="min", expected=0),
                    dict(path="/stock", operator="max", expected=0),
                    dict(path="/stock", operator="type", expected="integer"),
                ],
            ),
            dict(
                id="normal",
                description="保留正常库存。",
                input=3,
                assertions=[dict(path="/stock", operator="eq", expected=3)],
            ),
        ],
    )
    (tmp_path / "contract.json").write_text(json.dumps(policy))
    (tmp_path / "out").mkdir(exist_ok=True)
    return tmp_path


def business_options():
    """配置项目输出程序，不把自报布尔值作为业务判据。"""
    return dict(
        inputs=["runner.py"],
        contract="contract.json",
        argv=["{python}", "runner.py", "{request}", "{report}"],
    )


def test_business_real_cases_are_isolated_and_evaluated(business):
    """成功用例独立运行，失败的实际值由工具计算为诊断。

    Args:
        business: 独立业务工程。
    """
    result = runtime.business_contracts(
        business, {"runner.py": "python"}, business_options(), business / "out"
    )
    assert result["status"] == "pass"
    policy = json.loads((business / "contract.json").read_text())
    policy["cases"][0]["input"] = -1
    (business / "contract.json").write_text(json.dumps(policy))
    out = business / "bad"
    out.mkdir()
    result = runtime.business_contracts(
        business, {"runner.py": "python"}, business_options(), out
    )
    assert (
        result["status"] == "fail"
        and result["findings"][0]["rule"] == "BUSINESS-CONTRACT"
    )
    assert result["findings"][0]["line"] == 1
    assert not (business / "state").exists()


@pytest.mark.parametrize(
    "actual,operator,expected,passed",
    [
        (0, "min", 0, True),
        (-1, "min", 0, False),
        (1, "max", 1, True),
        (2, "max", 1, False),
        (True, "min", 0, False),
        ("1", "max", 2, False),
        (True, "eq", 1, False),
        ({"x": True}, "eq", {"x": 1}, False),
        (1.0, "eq", 1, False),
        ({"x": [1]}, "eq", {"x": [1]}, True),
        (None, "type", "null", True),
        (False, "type", "boolean", True),
        (1, "type", "integer", True),
        (1.2, "type", "number", True),
        (1, "type", "number", True),
        (True, "type", "number", False),
        ("a", "type", "string", True),
        ([], "type", "array", True),
        ({}, "type", "object", True),
    ],
)
def test_business_condition_boundaries(actual, operator, expected, passed):
    """类型、布尔数值边界及精确上下限不可隐式放宽。

    Args:
        actual: 实际值。
        operator: 声明的比较符。
        expected: 期望值。
        passed: 预期结果。
    """
    assert runtime.condition(actual, operator, expected) is passed


@pytest.mark.parametrize(
    "case",
    [
        "empty",
        "version",
        "extra",
        "id",
        "duplicate-id",
        "description",
        "empty-assertions",
        "assertion-extra",
        "pointer",
        "escape",
        "operator",
        "duplicate-condition",
        "numeric-bool",
        "type-name",
    ],
)
def test_business_contract_validation(business, case):
    """错误契约必须在执行项目程序前被拒绝。

    Args:
        business: 独立业务工程。
        case: 错误配置类型。
    """
    path = business / "contract.json"
    policy = json.loads(path.read_text())
    item = policy["cases"][0]
    assertion = item["assertions"][0]
    if case == "empty":
        policy["cases"] = []
    if case == "version":
        policy["version"] = True
    if case == "extra":
        policy["extra"] = 0
    if case == "id":
        item["id"] = ""
    if case == "duplicate-id":
        policy["cases"][1]["id"] = item["id"]
    if case == "description":
        item["description"] = "English only"
    if case == "empty-assertions":
        item["assertions"] = []
    if case == "assertion-extra":
        assertion["extra"] = 0
    if case == "pointer":
        assertion["path"] = "stock"
    if case == "escape":
        assertion["path"] = "/~2stock"
    if case == "operator":
        assertion["operator"] = "eval"
    if case == "duplicate-condition":
        item["assertions"].append(deepcopy(assertion))
    if case == "numeric-bool":
        assertion["expected"] = True
    if case == "type-name":
        assertion.update(operator="type", expected="anything")
    path.write_text(json.dumps(policy))
    with pytest.raises(CheckError):
        runtime.business_contracts(
            business, {"runner.py": "python"}, business_options(), business / "out"
        )
    assert not list((business / "out").iterdir())


@pytest.mark.parametrize(
    "case", ["stale", "nonce", "version", "missing-observation", "missing-value"]
)
def test_business_report_evidence(business, case):
    """新鲜标识与结构化输出必须匹配；业务字段缺失是明确失败。

    Args:
        business: 独立业务工程。
        case: 证据异常类型。
    """
    options = business_options()
    if case == "stale":
        (business / ".supervisor-business.json").write_text("{}")
        options["inputs"].append(".supervisor-business.json")
    else:
        text = (business / "runner.py").read_text()
        if case == "nonce":
            text = text.replace('run_id=r["run_id"]', 'run_id="old"')
        if case == "version":
            text = text.replace("version=1", "version=True")
        if case == "missing-observation":
            text = text.replace('observations={"stock":r["input"]}', "unexpected=True")
        if case == "missing-value":
            text = text.replace('{"stock":r["input"]}', "{}")
        (business / "runner.py").write_text(text)
    if case == "missing-value":
        assert (
            runtime.business_contracts(
                business, {"runner.py": "python"}, options, business / "out"
            )["status"]
            == "fail"
        )
    else:
        with pytest.raises(CheckError):
            runtime.business_contracts(
                business, {"runner.py": "python"}, options, business / "out"
            )


def test_json_pointer_and_strict_documents(tmp_path):
    """路径转义、数组索引及重复 JSON 字段均按严格协议处理。

    Args:
        tmp_path: 独立文件目录。
    """
    assert runtime.json_pointer({"a/b": {"~key": [4]}}, "/a~1b/~0key/0") == 4
    assert runtime.json_pointer(4, "") == 4
    with pytest.raises(CheckError):
        runtime.json_pointer([1], "/00")
    for text in ['{"a":1,"a":2}', '{"a":NaN}', '{"a":1e999}']:
        path = tmp_path / "bad.json"
        path.write_text(text)
        with pytest.raises((CheckError, ValueError)):
            runtime.read_json(path)
    link = tmp_path / "link.json"
    link.symlink_to(path)
    with pytest.raises(CheckError):
        runtime.read_json(link)


def test_runtime_configuration_authorization_and_policy_hash(project):
    """新执行器需要执行授权，引用规范自动纳入比较哈希。

    Args:
        project: 独立工程目录。
    """
    cfg = dict(
        checks=["runtime-dependencies"],
        settings={"runtime-dependencies": runtime_options()},
    )
    row = advanced_checks(project, cfg, files(), project / "out", "deep", False)[0]
    assert row["status"] == "not-run"
    config = project / "supervisor.toml"
    config.write_text(
        'version=1\nchecks=["runtime-dependencies"]\n[settings.runtime-dependencies]\narchitecture="architecture.json"\ninputs=["src"]\n[settings.runtime-dependencies.scenarios]\nload=["src/main.mjs","plugin"]\n'
    )
    assert load(project, config)["policy"] == ["architecture.json"]
    for scenarios in [None, {}, {"": ["run"]}, {"ok": []}, {"ok": "run"}]:
        with pytest.raises(ValueError):
            validate_settings(
                {
                    "runtime-dependencies": dict(
                        architecture="architecture.json", scenarios=scenarios
                    )
                }
            )


def test_runtime_links_dependencies_and_detects_indirect_workers(project, monkeypatch):
    """项目依赖以目录链接提供，依赖内部创建执行环境也不能漏报。

    Args:
        project: 独立工程目录。
        monkeypatch: 记录跨平台目录链接标志。
    """
    package = project / "node_modules/worker-launcher"
    package.mkdir(parents=True)
    (package / "package.json").write_text(
        '{"name":"worker-launcher","type":"module","main":"index.mjs"}'
    )
    (package / "index.mjs").write_text('import "node:worker_threads";')
    (project / "src/main.mjs").write_text('await import("worker-launcher");')
    original = Path.symlink_to
    calls = []

    def link(path, target, target_is_directory=False):
        """保留真实链接并记录目录语义。

        Args:
            path: 链接位置。
            target: 依赖目录。
            target_is_directory: 跨平台目录链接要求。
        """
        calls.append((target, target_is_directory))
        return original(path, target, target_is_directory=target_is_directory)

    monkeypatch.setattr(Path, "symlink_to", link)
    with pytest.raises(CheckError, match="未跟踪"):
        runtime.runtime_dependencies(
            project, files(), runtime_options(), project / "out"
        )
    assert calls == [(project / "node_modules", True)]


@pytest.mark.parametrize(
    "values,message",
    [
        (None, "必须是数组"),
        ([1], "非空字符串"),
        ([" "], "非空字符串"),
        (["a", "a"], "不得重复"),
    ],
)
def test_names_reject_specific_invalid_evidence(values, message):
    """逐项验证名称协议，避免后续异常掩盖校验缺失。

    Args:
        values: 不合法名称集合。
        message: 对应协议诊断。
    """
    with pytest.raises(CheckError, match=message):
        runtime.names(values, "名称")


@pytest.mark.parametrize(
    "name,message",
    [
        (None, "非空字符串"),
        ("", "非空字符串"),
        ("a\\b", "规范 POSIX"),
        ("a/../b", "规范 POSIX"),
        ("./a", "规范 POSIX"),
        ("/a", "规范 POSIX"),
        ("missing.mjs", "不存在"),
    ],
)
def test_canonical_path_protocol(project, name, message):
    """模块路径在访问文件之前必须通过规范校验。

    Args:
        project: 独立工程目录。
        name: 模块名。
        message: 应有诊断。
    """
    with pytest.raises(CheckError, match=message):
        runtime.canonical(project, name)


def test_business_and_runtime_policy_changes_are_rejected(
    project, business, monkeypatch
):
    """执行器改变原始业务或架构规范时拒绝报告通过。

    Args:
        project: 动态依赖工程。
        business: 业务工程。
        monkeypatch: 包装真实执行边界。
    """
    original = runtime.run

    def changed(command, work, output, label, timeout):
        """完成真实执行后改变规范字节。

        Args:
            command: 实际命令。
            work: 独立副本。
            output: 证据路径。
            label: 场景种类。
            timeout: 最大执行时间。
        """
        result = original(command, work, output, label, timeout)
        policy = (
            (project / "architecture.json")
            if label == "runtime"
            else (business / "contract.json")
        )
        policy.write_text(policy.read_text() + "\n")
        return result

    monkeypatch.setattr(runtime, "run", changed)
    with pytest.raises(CheckError, match="执行期间改变"):
        runtime.runtime_dependencies(
            project, files(), runtime_options(), project / "out"
        )
    out = business / "business-out"
    out.mkdir()
    with pytest.raises(CheckError, match="执行期间改变"):
        runtime.business_contracts(
            business, {"runner.py": "python"}, business_options(), out
        )


@pytest.mark.parametrize(
    "field,value,message",
    [
        ("version", 2, "版本必须"),
        ("modules", {}, "必须是数组"),
        ("modules", [1], "非空字符串"),
        ("edges", {}, "edges 必须"),
        ("edges", [None], "边字段"),
        (
            "edges",
            [dict(source="src/main.mjs", target="   ", external=True)],
            "目标不能为空",
        ),
        (
            "edges",
            [dict(source="src/main.mjs", target=1, external=True)],
            "目标不能为空",
        ),
    ],
)
def test_runtime_protocol_precise_validation(
    project, monkeypatch, field, value, message
):
    """协议类型错误必须产生该字段的错误，不能由后续异常代替。

    Args:
        project: 独立工程。
        monkeypatch: 替换报告收集器。
        field: 改动字段。
        value: 错误值。
        message: 应有字段诊断。
    """

    def change(data, work):
        """覆盖待验证字段。

        Args:
            data: 完整报告。
            work: 独立场景目录。
        """
        data.update({field: value})

    runtime_report(monkeypatch, change)
    options = runtime_options()
    options.update(
        runner="report",
        scenarios={"sample": ["collector", "{report}", "{scenario}", "{run_id}"]},
    )
    with pytest.raises(CheckError, match=message):
        runtime.runtime_dependencies(project, files(), options, project / "out")


@pytest.mark.parametrize(
    "scenarios", [{"s": [1]}, {"s": [""]}, {1: ["run"]}, {" ": ["run"]}]
)
def test_scenario_argument_types(scenarios):
    """启动参数和标识均须满足非空字符串协议。

    Args:
        scenarios: 无效场景命令。
    """
    with pytest.raises(ValueError, match="scenarios"):
        validate_settings(
            {
                "runtime-dependencies": dict(
                    architecture="architecture.json", scenarios=scenarios
                )
            }
        )


@pytest.mark.parametrize(
    "name,key",
    [("runtime-dependencies", "architecture"), ("business-contracts", "contract")],
)
@pytest.mark.parametrize("value", [None, " ", False])
def test_runtime_policy_configuration_required(name, key, value):
    """执行检查必须引用明确规范，空白与错误类型拒绝。

    Args:
        name: 检查器名称。
        key: 规范字段。
        value: 无效路径。
    """
    options = {key: value}
    if name == "runtime-dependencies":
        options["scenarios"] = {"sample": ["main.mjs"]}
    with pytest.raises(ValueError, match="非空规范路径"):
        validate_settings({name: options})


def test_runtime_report_symlink_rejected(project, monkeypatch):
    """即使链接目标在副本内，也不能用符号链接替代新报告。

    Args:
        project: 独立工程。
        monkeypatch: 构造替代报告文件。
    """

    def unchanged(data, work):
        """保留标准报告，随后仅替换存储形式。

        Args:
            data: 完整报告。
            work: 独立场景目录。
        """

    runtime_report(monkeypatch, unchanged)
    original = runtime.run

    def linked(command, work, output, label, timeout):
        """将实际生成的报告替换为链接。

        Args:
            command: 收集命令。
            work: 场景目录。
            output: 日志目录。
            label: 日志名称。
            timeout: 最大等待时间。
        """
        result = original(command, work, output, label, timeout)
        report = Path(command[1])
        target = work / "other.json"
        report.rename(target)
        report.symlink_to(target)
        return result

    monkeypatch.setattr(runtime, "run", linked)
    options = runtime_options()
    options.update(
        runner="report",
        scenarios={"sample": ["collector", "{report}", "{scenario}", "{run_id}"]},
    )
    with pytest.raises(CheckError, match="符号链接"):
        runtime.runtime_dependencies(project, files(), options, project / "out")


@pytest.mark.parametrize(
    "patch,message",
    [
        ({"files": []}, "非空扫描子集"),
        ({"files": ["unknown.mjs"]}, "非空扫描子集"),
        ({"scenarios": {}}, "非空 scenarios"),
        ({"scenarios": None}, "非空 scenarios"),
        ({"scenarios": {" ": ["src/main.mjs"]}}, "标识不能为空"),
        ({"scenarios": {1: ["src/main.mjs"]}}, "标识不能为空"),
        ({"runner": "browser"}, "必须为 node 或 report"),
    ],
)
def test_runtime_adapter_rejects_incomplete_scope(project, patch, message):
    """适配器拒绝空范围、缺失场景和未知执行环境。

    Args:
        project: 独立工程。
        patch: 覆盖的无效设置。
        message: 应有范围诊断。
    """
    options = runtime_options()
    options.update(patch)
    with pytest.raises(CheckError, match=message):
        runtime.runtime_dependencies(project, files(), options, project / "out")


def test_business_equal_objects_ignore_key_order():
    """对象键顺序不影响相等判断，双方都需规范化。"""
    assert runtime.condition({"b": 2, "a": 1}, "eq", {"a": 1, "b": 2})
    assert runtime.condition({"a": 1, "b": 2}, "eq", {"b": 2, "a": 1})


@pytest.mark.parametrize(
    "field,value,message",
    [
        ("version", 2, "版本必须"),
        ("cases", {}, "cases 必须为非空数组"),
        ("case", None, "用例字段无效"),
        ("description", 12, "中文语义说明"),
        ("assertions", {}, "非空 assertions"),
        ("assertion", None, "条件字段无效"),
        ("path", False, "必须为 JSON Pointer"),
        ("expected", True, "有限数字"),
    ],
)
def test_business_protocol_precise_validation(business, field, value, message):
    """契约字段错误必须在执行前得到具体协议诊断。

    Args:
        business: 业务工程。
        field: 错误字段。
        value: 错误值。
        message: 应有诊断。
    """
    path = business / "contract.json"
    data = json.loads(path.read_text())
    if field in {"version", "cases"}:
        data[field] = value
    elif field == "case":
        data["cases"][0] = value
    elif field in {"description", "assertions"}:
        data["cases"][0][field] = value
    elif field == "assertion":
        data["cases"][0]["assertions"][0] = value
    else:
        data["cases"][0]["assertions"][0][field] = value
    path.write_text(json.dumps(data))
    with pytest.raises(CheckError, match=message):
        runtime.business_contracts(
            business, {"runner.py": "python"}, business_options(), business / "out"
        )
    assert not list((business / "out").iterdir())


def test_unknown_business_type_rejected_before_execution(business):
    """未知字符串类型名必须直接拒绝，不留到业务结果计算。

    Args:
        business: 业务工程。
    """
    p = business / "contract.json"
    data = json.loads(p.read_text())
    data["cases"][0]["assertions"][0].update(operator="type", expected="not-a-type")
    p.write_text(json.dumps(data))
    with pytest.raises(CheckError, match="业务类型名无效"):
        runtime.business_contracts(
            business, {"runner.py": "python"}, business_options(), business / "out"
        )


def test_runtime_edges_across_scenarios(project):
    """合并重复观察的依赖关系并保留场景及跨层判据。

    Args:
        project: 独立工程。
    """
    options = runtime_options()
    options["scenarios"]["repeat"] = ["src/main.mjs", "plugin"]
    result = runtime.runtime_dependencies(project, files(), options, project / "out")
    (edge,) = result["runtime_edges"]
    assert edge["source"] == "src/main.mjs" and edge["target"] == "src/plugin.mjs"
    assert edge["allowed"] and edge["scenarios"] == ["load-plugin", "repeat"]


@pytest.mark.parametrize(
    "observed,expected",
    [
        (["idle", "running", "done"], True),
        (["idle", "running", "running", "done"], True),
        (["idle", "done"], False),
        (["idle", "running"], False),
        (["running", "done"], False),
        (["idle", "running", "done", "running", "done"], False),
        ([], False),
        (None, False),
    ],
)
def test_transition_evidence(business, observed, expected):
    """状态序列必须覆盖起点、允许边和终点，拒绝跳步和终态回退。

    Args:
        business: 独立业务工程。
        observed: 运行时状态序列。
        expected: 是否符合业务契约。
    """
    states = dict(
        initial="idle",
        terminal=["done"],
        allowed=[["idle", "running"], ["running", "running"], ["running", "done"]],
    )
    file = business / "contract.json"
    policy = json.loads(file.read_text())
    policy["cases"][0].update(
        input=observed,
        assertions=[dict(path="/stock", operator="transitions", expected=states)],
    )
    file.write_text(json.dumps(policy))
    row = runtime.business_contracts(
        business, {"runner.py": "python"}, business_options(), business / "out"
    )
    assert row["status"] == ("pass" if expected else "fail")


@pytest.mark.parametrize(
    "original,actual,result",
    [
        ("9007199254740993", 9007199254740992, "fail"),
        ("9007199254740993", 9007199254740993, "pass"),
        ("1.23e2", 123, "pass"),
        ("1", True, "fail"),
        ("9007199254740990.1", 9007199254740990, "invalid"),
        ("1e-5000", 0, "invalid"),
    ],
)
def test_exact_integer_contract(business, original, actual, result):
    """十进制原文不能先经过双精度转换，非整数契约在运行前拒绝。

    Args:
        business: 业务工程。
        original: 原文。
        actual: 观测整数。
        result: 预期检查结果。
    """
    file = business / "contract.json"
    policy = json.loads(file.read_text())
    policy["cases"][0].update(
        input=actual,
        assertions=[dict(path="/stock", operator="exact_integer", expected=original)],
    )
    file.write_text(json.dumps(policy))
    args = (business, {"runner.py": "python"}, business_options(), business / "out")
    if result == "invalid":
        with pytest.raises(CheckError):
            runtime.business_contracts(*args)
        assert not list((business / "out").iterdir())
    else:
        assert runtime.business_contracts(*args)["status"] == result


@pytest.mark.parametrize(
    "edges",
    [
        [["idle", "done"], ["done", "idle"]],
        [["idle", "done"], ["idle", "done"]],
        [["idle", "idle"]],
        [["idle", "done"], ["missing", "idle"]],
        [["idle", "done", "extra"]],
    ],
)
def test_invalid_transition_policy(edges):
    """拒绝终态出边、重复边、不可达状态和畸形边。

    Args:
        edges: 待验证的允许转换表。
    """
    with pytest.raises(CheckError):
        runtime.validate_transitions(
            dict(initial="idle", terminal=["done"], allowed=edges)
        )


@pytest.mark.parametrize(
    "received,passed", [(1, True), (True, False), (1.0, False), (None, False)]
)
def test_cross_module_observations(business, received, passed):
    """跨模块同一业务标识须存在且 JSON 类型一致。

    Args:
        business: 隔离场景。
        received: 下游实际接收的值，为空时模拟字段缺失。
        passed: 是否应当通过。
    """
    path = business / "contract.json"
    case = json.loads(path.read_text())["cases"][0]
    case["input"] = {
        "sent": {"id": 1},
        "received": {} if received is None else {"id": received},
    }
    assertion = dict(
        path="/stock/received/id", operator="same_as", expected="/stock/sent/id"
    )
    case["assertions"] = [assertion]
    path.write_text(json.dumps(dict(version=1, cases=[case])))
    result = runtime.business_contracts(
        business, {"runner.py": "python"}, business_options(), business / "out"
    )
    assert result["status"] == ("pass" if passed else "fail")
    assertion["expected"] = assertion["path"]
    path.write_text(json.dumps(dict(version=1, cases=[case])))
    with pytest.raises(runtime.CheckError, match="跨模块"):
        runtime.business_contracts(
            business, {"runner.py": "python"}, business_options(), business / "out"
        )


def test_same_records(business):
    """按任务编号比对状态，不接受丢失、重复、类型变化或缺失字段。

    Args:
        business: 独立业务工程。
    """
    policy = business / "contract.json"
    case = json.loads(policy.read_text())["cases"][0]
    spec = dict(path="/stock/sent", key="id", fields=["state"])
    task = dict(id=1, state=True)
    other = dict(id=2, state=False)
    original = [task, other]
    case["input"] = dict(sent=original, received=[other, task])
    case["assertions"] = [
        dict(path="/stock/received", operator="same_records", expected=spec)
    ]
    policy.write_text(json.dumps(dict(version=1, cases=[case])))
    result = runtime.business_contracts(
        business, {"runner.py": "python"}, business_options(), business / "out"
    )
    assert result["status"] == "pass"
    for bad in [
        [],
        [task],
        [task, task],
        [other, dict(id=1)],
        [other, dict(id=True, state=True)],
        [other, dict(id=1, state=1)],
        [other, dict(id="1", state=True)],
    ]:
        assert not runtime.same_records(bad, original, spec)
        assert not runtime.same_records(original, bad, spec)
    spec["fields"] = []
    policy.write_text(json.dumps(dict(version=1, cases=[case])))
    with pytest.raises(runtime.CheckError, match="比较字段"):
        runtime.business_contracts(
            business, {"runner.py": "python"}, business_options(), business / "out"
        )
