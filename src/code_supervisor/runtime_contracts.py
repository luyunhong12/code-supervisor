"""执行隔离场景并验证动态依赖证据和声明式业务条件。"""

from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path, PurePosixPath
import uuid
import re
from urllib.parse import quote

from .architecture import architecture_findings, load_architecture
from .checks import CHINESE, finding
from .config import inside
from .tasks import CheckError, argv, run, save, snapshot


def require(condition, message):
    """拒绝无法证明完整性的输入与证据。

    Args:
        condition: 必须满足的布尔条件。
        message: 失败原因。
    """
    if not condition:
        raise CheckError(message)


def read_json(path):
    """拒绝重复字段、非有限数值和链接形式的报告。

    Args:
        path: JSON 文件路径。
    """

    def pairs(items):
        """将唯一键值对转换为映射。

        Args:
            items: 解码器提供的字段序列。
        """
        result = dict(items)
        require(len(result) == len(items), "JSON 包含重复字段")
        return result

    require(not path.is_symlink(), "证据不能是符号链接")
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs)
    json.dumps(data, allow_nan=False)
    return data


def names(values, label):
    """核对不重复的非空字符串数组。

    Args:
        values: 输入名称序列。
        label: 诊断标签。
    """
    require(isinstance(values, list), label + " 必须是数组")
    require(
        all(isinstance(v, str) and v.strip() for v in values),
        label + " 必须包含非空字符串",
    )
    require(len(values) == len(set(values)), label + " 不得重复")
    return values


def workspace(root, files, options, output):
    """复制完整选定源码，并连接项目已经安装的 Node 依赖。

    Args:
        root: 原始工程根目录。
        files: 本次选定的源码名称。
        options: 含显式 inputs 的执行配置。
        output: 独立场景目录。
    """
    work = snapshot(root, output, options)
    require(all((work / name).is_file() for name in files), "inputs 未包含全部选定源码")
    if (root / "node_modules").is_dir():
        (work / "node_modules").symlink_to(
            root / "node_modules", target_is_directory=True
        )
    return work


def canonical(work, name):
    """验证报告里的模块是存在的规范工程内路径。

    Args:
        work: 场景副本根目录。
        name: 报告中的相对模块路径。
    """
    require(isinstance(name, str) and bool(name), "模块路径必须为非空字符串")
    require(
        PurePosixPath(name).as_posix() == name
        and "\\" not in name
        and not name.startswith("/")
        and ".." not in PurePosixPath(name).parts,
        "模块路径必须为规范 POSIX 路径",
    )
    require(inside(work, name).is_file(), "运行时模块不存在：" + name)
    return name


def runtime_dependencies(root, files, options, output):
    """运行每个声明场景，按完整模块分类表验证实际解析的加载边。

    Args:
        root: 原始工程根目录。
        files: 扫描得到的源码及语言映射。
        options: 场景命令、runner、inputs 与 architecture 路径。
        output: 独立证据目录。
    """
    policy, digest = load_architecture(root, options["architecture"])
    selected = options.get("files", list(files))
    require(
        bool(selected) and set(selected) <= set(files),
        "运行时 files 必须是非空扫描子集",
    )
    scenarios = options.get("scenarios")
    require(isinstance(scenarios, dict) and bool(scenarios), "须配置非空 scenarios")
    runner = options.get("runner", "node")
    require(
        runner in {"node", "report"},
        "runtime-dependencies.runner 必须为 node 或 report",
    )
    findings, records, observed = [], [], set()
    merged = {}
    internal = set(selected) | {item["path"] for item in policy["modules"]}
    for index, (scenario, command) in enumerate(scenarios.items()):
        require(
            isinstance(scenario, str) and bool(scenario.strip()), "场景标识不能为空"
        )
        folder = output / str(index)
        folder.mkdir()
        work = workspace(root, selected, options, folder)
        report = work / ".supervisor-runtime.json"
        require(not report.exists(), "输入副本包含旧运行时报告")
        nonce = uuid.uuid4().hex
        command = argv(
            {"argv": command},
            "argv",
            {
                "{workspace}": str(work),
                "{report}": str(report),
                "{scenario}": scenario,
                "{run_id}": nonce,
            },
        )
        if runner == "node":
            canonical(work, command[0])
            metadata = dict(
                root=str(work), report=str(report), scenario=scenario, run_id=nonce
            )
            preload = (
                Path(__file__).with_name("runtime_trace.mjs").as_uri()
                + "?config="
                + quote(json.dumps(metadata), safe="")
            )
            command = [
                "node",
                "--import",
                preload,
                str(work / command[0]),
                *command[1:],
            ]
        run(command, work, folder, "runtime", options.get("timeout", 300))
        data = read_json(report)
        require(
            isinstance(data, dict)
            and set(data)
            == {"version", "scenario", "run_id", "modules", "edges", "unsupported"},
            "运行时报告字段不完整",
        )
        require(
            type(data["version"]) is int and data["version"] == 1,
            "运行时报告版本必须为 1",
        )
        require(
            (data["scenario"], data["run_id"]) == (scenario, nonce),
            "运行时报告不属于本次场景",
        )
        require(data["unsupported"] == [], "场景含未跟踪的执行环境，不能视为完整验证")
        modules = names(data["modules"], "modules")
        require(bool(modules), "运行时没有模块证据")
        for name in modules:
            canonical(work, name)
        require(isinstance(data["edges"], list), "edges 必须是数组")
        graph = {name: [] for name in modules}
        unique = set()
        for edge in data["edges"]:
            require(
                isinstance(edge, dict)
                and set(edge) == {"source", "target", "external"},
                "动态依赖边字段无效",
            )
            require(type(edge["external"]) is bool, "external 必须为布尔值")
            require(edge["source"] in graph, "依赖来源未记录为已观察模块")
            target = edge["target"]
            require(
                isinstance(target, str) and bool(target.strip()), "依赖目标不能为空"
            )
            token = (edge["source"], target, edge["external"])
            require(token not in unique, "动态依赖边重复")
            unique.add(token)
            if edge["external"]:
                require(
                    target not in internal and target not in graph,
                    "内部模块不能标为外部依赖",
                )
            else:
                canonical(work, target)
                require(target in graph, "内部依赖目标缺少观察证据")
            graph[edge["source"]].append(
                dict(
                    resolved=target,
                    module=target,
                    dependencyTypes=["npm"] if edge["external"] else [],
                )
            )
        current, evidence = architecture_findings(
            work,
            selected,
            {"modules": [dict(source=n, dependencies=v) for n, v in graph.items()]},
            policy,
        )
        for edge in evidence["edges"]:
            key = (edge["source"], edge["target"], edge["target_layer"])
            merged.setdefault(key, dict(edge, scenarios=[]))["scenarios"].append(
                scenario
            )
        findings.extend(current)
        observed.update(set(modules) & set(selected))
        records.append(
            dict(scenario=scenario, report=str(report), architecture=evidence)
        )
    missing = sorted(set(selected) - observed)
    require(not missing, "场景未观察到选定模块：" + ", ".join(missing))
    require(
        load_architecture(root, options["architecture"])[1] == digest,
        "动态依赖规范在执行期间改变",
    )
    return dict(
        status="fail" if findings else "pass",
        findings=findings,
        evidence=save(output, "runtime-dependencies", records),
        observed=sorted(observed),
        runtime_edges=list(merged.values()),
        policy_sha256=digest,
        scope="仅验证声明场景中的实际模块解析边；Node 内置收集器限当前进程，子进程/Worker 需提供完整报告接入口。未执行路径不作保证。",
    )


def json_pointer(value, path):
    """读取严格 JSON Pointer，不执行表达式或隐式类型转换。

    Args:
        value: 实际业务输出。
        path: 经过验证的 JSON Pointer。
    """
    for piece in path.split("/")[1:]:
        key = piece.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list):
            require(
                key.isdigit() and str(int(key)) == key, "数组下标必须为规范非负整数"
            )
            value = value[int(key)]
        else:
            value = value[key]
    return value


def validate_transitions(policy):
    """在运行用例前验证起点、终点和允许的状态边。

    Args:
        policy: 状态转换契约。
    """
    require(
        isinstance(policy, dict) and set(policy) == {"initial", "terminal", "allowed"},
        "状态契约须包含 initial、terminal、allowed",
    )
    initial = policy["initial"]
    terminal = names(policy["terminal"], "终态")
    edges = policy["allowed"]
    require(
        isinstance(initial, str)
        and initial.strip()
        and terminal
        and isinstance(edges, list)
        and edges,
        "状态契约缺少起点、终点或转换",
    )
    graph = {}
    for edge in edges:
        require(
            isinstance(edge, list)
            and len(edge) == 2
            and all(isinstance(v, str) and v.strip() for v in edge),
            "状态边必须为两个非空字符串",
        )
        start, end = edge
        targets = graph.setdefault(start, set())
        require(
            start not in terminal and end not in targets,
            "终态不能继续转换，状态边不得重复",
        )
        targets.add(end)
    reachable = set()
    pending = [initial]
    while pending:
        state = pending.pop()
        if state not in reachable:
            reachable.add(state)
            pending.extend(graph.get(state, ()))
    require(
        set(terminal).issubset(reachable) and set(graph).issubset(reachable),
        "存在不可达的状态",
    )


def indexed_records(rows, field):
    """按稳定业务标识建立索引，拒绝空批次、重复标识和隐式类型转换。

    Args:
        rows: 模块输出的记录列表。
        field: 记录内用作关联键的字段。
    """
    if not isinstance(rows, list) or not rows:
        return None
    result = {}
    for row in rows:
        key = row.get(field) if isinstance(row, dict) else None
        if type(key) not in (str, int) or not str(key).strip() or key in result:
            return None
        result[key] = row
    return result


def same_records(actual, reference, spec):
    """按业务标识核对跨模块记录及指定字段，允许顺序变化。

    Args:
        actual: 下游实际记录。
        reference: 上游参照记录。
        spec: 声明关联键与必需字段的条件。
    """
    left = indexed_records(actual, spec["key"])
    right = indexed_records(reference, spec["key"])
    return bool(
        left
        and right
        and left.keys() == right.keys()
        and all(
            field in left[key]
            and field in right[key]
            and condition(left[key][field], "eq", right[key][field])
            for key in left
            for field in spec["fields"]
        )
    )


def condition(actual, operator, expected):
    """计算声明式业务条件，布尔值不冒充数值。

    Args:
        actual: 项目本次输出的值。
        operator: 相等、边界、类型、精确整数或状态轨迹条件。
        expected: 契约要求的值或类型名。
    """
    if operator == "transitions":
        return (
            isinstance(actual, list)
            and bool(actual)
            and actual[0] == expected["initial"]
            and actual[-1] in expected["terminal"]
            and all([a, b] in expected["allowed"] for a, b in zip(actual, actual[1:]))
        )
    if operator == "exact_integer":
        return type(actual) is int and Decimal(expected) == actual
    if operator == "eq":
        return json.dumps(actual, sort_keys=True) == json.dumps(
            expected, sort_keys=True
        )
    if operator == "type":
        kinds = {
            "null": (type(None),),
            "boolean": (bool,),
            "string": (str,),
            "integer": (int,),
            "number": (int, float),
            "array": (list,),
            "object": (dict,),
        }
        return type(actual) in kinds[expected]
    if type(actual) not in {int, float}:
        return False
    return actual >= expected if operator == "min" else actual <= expected


def business_contracts(root, files, options, output):
    """执行独立业务用例，由检查器计算实际输出是否满足声明条件。

    Args:
        root: 原始工程根目录。
        files: 本次扫描范围。
        options: contract、inputs 与 argv，支持 request/report 占位符。
        output: 独立证据目录。
    """
    path = inside(root, options["contract"])
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    policy = read_json(path)
    require(
        isinstance(policy, dict) and set(policy) == {"version", "cases"},
        "业务契约须包含 version/cases",
    )
    require(
        type(policy["version"]) is int and policy["version"] == 1,
        "业务契约版本必须为 1",
    )
    cases = policy["cases"]
    require(isinstance(cases, list) and bool(cases), "业务契约 cases 必须为非空数组")
    ids = []
    for case in cases:
        require(
            isinstance(case, dict)
            and set(case) == {"id", "description", "input", "assertions"},
            "业务用例字段无效",
        )
        ids.append(case["id"])
        require(
            isinstance(case["description"], str)
            and CHINESE.search(case["description"]),
            "业务用例须有中文语义说明",
        )
        assertions = case["assertions"]
        require(
            isinstance(assertions, list) and bool(assertions),
            "业务用例须有非空 assertions",
        )
        unique = set()
        for assertion in assertions:
            require(
                isinstance(assertion, dict)
                and set(assertion) == {"path", "operator", "expected"},
                "业务条件字段无效",
            )
            pointer, operator, expected = (
                assertion["path"],
                assertion["operator"],
                assertion["expected"],
            )
            require(
                isinstance(pointer, str) and (pointer == "" or pointer.startswith("/")),
                "条件路径必须为 JSON Pointer",
            )
            require(not re.search(r"~(?:[^01]|$)", pointer), "JSON Pointer 转义无效")
            require(
                operator
                in {
                    "eq",
                    "same_as",
                    "same_records",
                    "min",
                    "max",
                    "type",
                    "transitions",
                    "exact_integer",
                },
                "业务条件运算符无效",
            )
            if operator == "same_records":
                require(
                    isinstance(expected, dict)
                    and set(expected) == {"path", "key", "fields"}
                    and isinstance(expected["key"], str)
                    and expected["key"].strip(),
                    "记录比较需提供 path、key、fields",
                )
                require(names(expected["fields"], "比较字段"), "比较字段不能为空")
                expected = expected["path"]
            if operator in {"same_as", "same_records"}:
                require(
                    isinstance(expected, str)
                    and expected.startswith("/")
                    and not re.search(r"~(?:[^01]|$)", expected)
                    and expected != pointer,
                    "跨模块比较需要另一条有效的 JSON Pointer",
                )
            if operator == "transitions":
                validate_transitions(expected)
            if operator == "exact_integer":
                require(
                    isinstance(expected, str)
                    and re.fullmatch(
                        r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", expected
                    ),
                    "精确整数须使用十进制原文",
                )
                try:
                    exact = Decimal(expected)
                except InvalidOperation as exc:
                    raise CheckError("十进制原文无效") from exc
                require(exact == exact.to_integral_value(), "十进制原文包含非零小数")
            require((pointer, operator) not in unique, "业务条件重复")
            unique.add((pointer, operator))
            if operator in {"min", "max"}:
                require(type(expected) in {int, float}, "数值边界必须为有限数字")
            if operator == "type":
                require(
                    isinstance(expected, str)
                    and expected
                    in {
                        "null",
                        "boolean",
                        "string",
                        "integer",
                        "number",
                        "array",
                        "object",
                    },
                    "业务类型名无效",
                )
    names(ids, "业务用例标识")
    findings, records = [], []
    for index, case in enumerate(cases):
        folder = output / str(index)
        folder.mkdir()
        work = workspace(root, files, options, folder)
        response = work / ".supervisor-business.json"
        require(not response.exists(), "输入副本包含旧业务报告")
        nonce = uuid.uuid4().hex
        request = save(
            folder,
            "request",
            dict(version=1, case=case["id"], run_id=nonce, input=case["input"]),
        )
        command = argv(
            options,
            "argv",
            {"{workspace}": str(work), "{request}": request, "{report}": str(response)},
        )
        run(command, work, folder, "business", options.get("timeout", 300))
        data = read_json(response)
        require(
            isinstance(data, dict)
            and set(data) == {"version", "case", "run_id", "observations"},
            "业务报告字段无效",
        )
        require(
            type(data["version"]) is int and data["version"] == 1,
            "业务报告版本必须为 1",
        )
        require(
            (data["case"], data["run_id"]) == (case["id"], nonce),
            "业务报告不属于本次用例",
        )
        results = []
        for assertion in case["assertions"]:
            try:
                actual = json_pointer(data["observations"], assertion["path"])
                operator, expected = assertion["operator"], assertion["expected"]
                if operator == "same_records":
                    passed = same_records(
                        actual,
                        json_pointer(data["observations"], expected["path"]),
                        expected,
                    )
                elif operator == "same_as":
                    expected = json_pointer(data["observations"], expected)
                    passed = condition(actual, "eq", expected)
                else:
                    passed = condition(actual, operator, expected)
            except (KeyError, IndexError, TypeError):
                actual, passed = None, False
            results.append(dict(assertion, actual=actual, passed=passed))
            if not passed:
                findings.append(
                    finding(
                        options["contract"],
                        1,
                        "BUSINESS-CONTRACT",
                        f"{case['id']}：{assertion['path']} 未满足 {assertion['operator']} 条件",
                    )
                )
        records.append(
            dict(
                case=case["id"],
                description=case["description"],
                assertions=results,
                report=str(response),
            )
        )
    require(
        hashlib.sha256(path.read_bytes()).hexdigest() == digest,
        "业务契约在执行期间改变",
    )
    return dict(
        status="fail" if findings else "pass",
        findings=findings,
        evidence=save(output, "business-contracts", records),
        policy_sha256=digest,
        scope="验证显式业务用例、边界值及状态输出；不自动推断需求是否正确或场景是否穷尽。判定由工具计算，不接受项目自报通过标志。",
    )
