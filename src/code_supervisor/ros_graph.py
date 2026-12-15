"""从源码核对 ROS 2 通信端点与 Python 启动参数，全程不执行目标工程。"""

import ast
from collections import defaultdict
import re

from .checks import finding
from .cpp import nodes
from .tasks import CheckError, save

ROLES = {
    "create_publisher": "publisher",
    "create_subscription": "subscription",
    "create_service": "service",
    "create_client": "client",
}
DEFAULT = ("reliable", "volatile")
SENSOR = ("best_effort", "volatile")


def sources(files, options):
    """限制到配置范围内的 C++ 与 Python 文件。

    Args:
        files: 扫描范围。
        options: 检查器选项。
    """
    names = options.get(
        "files", [key for key, lang in files.items() if lang in {"cpp", "python"}]
    )
    if (
        not names
        or len(names) != len(set(names))
        or any(files.get(name) not in {"python", "cpp"} for name in names)
    ):
        raise CheckError("files 必须是范围内非空且不重复的 Python 或 C++ 路径")
    return names


def symbol(expr):
    """提取普通函数调用或属性调用的末级标识。

    Args:
        expr: Python 表达式节点。
    """
    return getattr(expr, "attr", getattr(expr, "id", None))


def argument(call, index, key):
    """兼容位置和关键字参数。

    Args:
        call: Python 调用节点。
        index: 位置参数下标。
        key: 参数名称。
    """
    if len(call.args) > index:
        return call.args[index]
    return next((item.value for item in call.keywords if item.arg == key), None)


def literal(expr):
    """仅接受字符串常量。

    Args:
        expr: Python 语法节点。
    """
    return (
        expr.value
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str)
        else None
    )


def python_qos(expr):
    """识别队列深度、传感器预设及显式策略，未识别的表达式保留未知。

    Args:
        expr: Python 的 QoS 参数节点。
    """
    if isinstance(expr, ast.Constant) and type(expr.value) is int and expr.value > 0:
        return DEFAULT
    if symbol(expr) == "qos_profile_sensor_data":
        return SENSOR
    if not isinstance(expr, ast.Call) or symbol(expr.func) != "QoSProfile" or expr.args:
        return None
    policies = dict(zip(("reliability", "durability"), DEFAULT))
    for item in expr.keywords:
        if item.arg is None:
            return None
        if item.arg in policies:
            policies[item.arg] = (symbol(item.value) or "").lower()
    if policies["reliability"] not in {"best_effort", "reliable"} or policies[
        "durability"
    ] not in {"volatile", "transient_local"}:
        return None
    return policies["reliability"], policies["durability"]


def client_bindings(tree, call, service, endpoint):
    """展开同一类中直接调用客户端包装方法的字面量实参。

    Args:
        tree: 当前模块语法树。
        call: 创建客户端的调用。
        service: 服务类型表达式。
        endpoint: 服务名表达式。
    """
    if (
        not isinstance(service, ast.Name)
        or not isinstance(endpoint, ast.BinOp)
        or not isinstance(endpoint.op, ast.Add)
    ):
        return
    prefix = literal(endpoint.left)
    if prefix is None or not isinstance(endpoint.right, ast.Name):
        return
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for method in cls.body:
            if not isinstance(method, ast.FunctionDef) or call not in ast.walk(method):
                continue
            params = [arg.arg for arg in method.args.args]
            keys = [service.id, endpoint.right.id]
            if not params or params[0] != "self" or not set(keys) <= set(params[1:]):
                return
            if any(
                isinstance(ref, ast.Name)
                and isinstance(ref.ctx, ast.Store)
                and ref.id in keys
                for ref in ast.walk(method)
            ):
                return
            for use in ast.walk(cls):
                if (
                    isinstance(use, ast.Call)
                    and isinstance(use.func, ast.Attribute)
                    and isinstance(use.func.value, ast.Name)
                    and use.func.value.id == "self"
                    and use.func.attr == method.name
                ):
                    kind, suffix = [
                        argument(use, params.index(key) - 1, key) for key in keys
                    ]
                    value = literal(suffix)
                    yield use.lineno, kind, (
                        prefix + value if value is not None else None
                    )
            return


def python_endpoints(path):
    """从 Python 调用解析消息、服务、导入别名及 QoS。

    Args:
        path: Python 源文件。
    """
    tree = ast.parse(path.read_text())
    aliases = defaultdict(set)
    for item in ast.walk(tree):
        if (
            isinstance(item, ast.ImportFrom)
            and item.module
            and re.fullmatch(r"\w+\.(msg|srv|action)", item.module)
        ):
            for alias in item.names:
                aliases[alias.asname or alias.name].add(
                    item.module.replace(".", "/") + "/" + alias.name
                )
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        action = {"ActionClient": "action_client", "ActionServer": "action_server"}.get(
            symbol(call.func)
        )
        if action:
            token = argument(call, 1, "action_type")
            endpoint = argument(call, 2, "action_name")
            raw = ast.unparse(token) if token else ""
            candidates = aliases.get(raw, {raw.replace(".", "/")})
            yield call.lineno, action, literal(endpoint), (
                next(iter(candidates)) if len(candidates) == 1 else None
            ), None
            continue
        role = ROLES.get(symbol(call.func))
        if not role:
            continue
        topic = role in {"publisher", "subscription"}
        expr = argument(call, 0, "msg_type" if topic else "srv_type")
        endpoint = argument(call, 1, "topic" if topic else "srv_name")
        bindings = (
            list(client_bindings(tree, call, expr, endpoint))
            if role == "client"
            else []
        )
        qos = (
            python_qos(argument(call, 2 if role == "publisher" else 3, "qos_profile"))
            if topic
            else None
        )
        for line, token, name in bindings or [(call.lineno, expr, literal(endpoint))]:
            raw = ast.unparse(token) if token else ""
            candidates = aliases.get(raw, {raw.replace(".", "/")})
            kind = next(iter(candidates)) if len(candidates) == 1 else None
            yield line, role, name, kind, qos


def cpp_qos(text):
    """解析常见 C++ QoS 构造与链式策略，按调用顺序取值。

    Args:
        text: 去除空白的参数表达式。
    """
    if re.fullmatch(r"[1-9]\d*", text):
        return DEFAULT
    match = re.fullmatch(
        r"(?:rclcpp::)?(SensorDataQoS\(\)|QoS\([1-9]\d*\))((?:\.(?:reliable|best_effort|transient_local|durability_volatile)\(\))*)",
        text,
    )
    if not match:
        return None
    reliability, durability = SENSOR if match[1].startswith("Sensor") else DEFAULT
    for op in re.findall(r"\.(\w+)\(\)", match[2]):
        if op in {"reliable", "best_effort"}:
            reliability = op
        else:
            durability = "volatile" if op == "durability_volatile" else op
    return reliability, durability


def cpp_endpoints(path, aliases):
    """只提取语法树中的真实调用及 using 类型别名。

    Args:
        path: C++ 源码路径。
        aliases: 当前检查范围的类型别名候选集。
    """
    from .cpp import parse_native

    tree, _ = parse_native(path, path.read_bytes())
    if tree.root_node.has_error:
        raise CheckError(f"{path.name} C++ 语法树不完整")
    for node in nodes(tree.root_node):
        if node.type == "alias_declaration":
            key = node.child_by_field_name("name").text.decode()
            value = (
                node.child_by_field_name("type")
                .text.decode()
                .replace("::", "/")
                .lstrip("/")
            )
            aliases[key].add(value)
        if node.type != "call_expression":
            continue
        target = node.child_by_field_name("function").text.decode()
        match = re.search(
            r"(?:^|\.|->|::)(create_\w+)\s*(?:<\s*([\w:]+)\s*(?:,.*)?>)?$", target, re.S
        )
        if not match:
            continue
        action = target.lstrip(":").startswith("rclcpp_action::") and match[1] in {
            "create_client",
            "create_server",
        }
        role = (
            "action_" + match[1].removeprefix("create_")
            if action
            else ROLES.get(match[1])
        )
        if not role:
            continue
        args = [
            item.text.decode()
            for item in node.child_by_field_name("arguments").named_children
            if item.type != "comment"
        ]
        if action:
            args = args[1:]
        name = args[0][1:-1] if args and re.fullmatch(r'"[^"\\]+"', args[0]) else None
        qos = (
            cpp_qos("".join(args[1].split()))
            if role in {"publisher", "subscription"} and len(args) > 1
            else None
        )
        yield node.start_point.row + 1, role, name, (match[2] or "").replace(
            "::", "/"
        ).lstrip("/"), qos


def compare_group(group, issues, manual, require_peers):
    """检查同名端点类型与发布端提供的策略能否满足订阅请求。

    Args:
        group: 同类同名端点。
        issues: 明确的接口冲突。
        manual: 未发现对端的位置。
        require_peers: 是否将未配对作为问题。
    """
    for item in group:
        if item["type"] != group[0]["type"]:
            issues.append(
                finding(
                    item["file"],
                    item["line"],
                    "ROS-TYPE-MISMATCH",
                    f"{item['name']} 类型 {item['type']} 与 {group[0]['file']}:{group[0]['line']} 的 {group[0]['type']} 不一致",
                )
            )
    if len({item["role"] for item in group}) == 1:
        item = group[0]
        if require_peers:
            issues.append(
                finding(
                    item["file"],
                    item["line"],
                    "ROS-PEER",
                    f"{item['name']} 缺少配对端点",
                )
            )
            return
        manual.append(
            dict(
                file=item["file"],
                line=item["line"],
                reason=f"{item['name']} 在扫描范围内缺少对端，需人工核对外部节点",
            )
        )
    for pub in group:
        if pub["role"] != "publisher" or not pub["qos"]:
            continue
        for sub in group:
            if (
                sub["role"] != "subscription"
                or not sub["qos"]
                or sub["type"] != pub["type"]
            ):
                continue
            for index, policy, low, high in (
                (0, "可靠性", "best_effort", "reliable"),
                (1, "持久性", "volatile", "transient_local"),
            ):
                if pub["qos"][index] == low and sub["qos"][index] == high:
                    issues.append(
                        finding(
                            sub["file"],
                            sub["line"],
                            "ROS-QOS",
                            f"{sub['name']} {policy}要求 {high}，发布端 {pub['file']}:{pub['line']} 提供 {low}",
                        )
                    )


def graph(root, files, options, output):
    """对照所选端点，保留无法静态核实的调用位置。

    Args:
        root: 工程根目录。
        files: 扫描范围。
        options: 可选的源码文件清单。
        output: 证据目录。
    """
    aliases = defaultdict(set)
    raw = []
    for path in sources(files, options):
        calls = (
            cpp_endpoints(root / path, aliases)
            if files[path] == "cpp"
            else python_endpoints(root / path)
        )
        for line, role, name, kind, qos in calls:
            raw.append(
                dict(file=path, line=line, role=role, name=name, type=kind, qos=qos)
            )
    if not raw:
        raise CheckError("未找到 ROS 2 通信端点")
    groups = defaultdict(list)
    issues, manual = [], []
    for item in raw:
        path, kind = item["file"], item["type"]
        if files[path] == "cpp" and kind in aliases:
            item["type"] = kind = (
                next(iter(aliases[kind])) if len(aliases[kind]) == 1 else None
            )
        topic = item["role"] in {"publisher", "subscription"}
        if (
            not item["name"]
            or not kind
            or not re.fullmatch(r"\w+/(msg|srv|action)/\w+", kind)
        ):
            manual.append(
                dict(
                    file=path,
                    line=item["line"],
                    reason="名称或类型无法解析，需人工确认",
                )
            )
            continue
        family = (
            "msg"
            if topic
            else "action" if item["role"].startswith("action_") else "srv"
        )
        if kind.split("/")[1] != family:
            issues.append(
                finding(path, item["line"], "ROS-KIND", f"{item['role']} 不支持 {kind}")
            )
        if topic and not item["qos"]:
            manual.append(
                dict(file=path, line=item["line"], reason="QoS 策略未知，需人工确认")
            )
        groups[family, item["name"]].append(item)
    incomplete = bool(manual)
    for group in groups.values():
        compare_group(group, issues, manual, options.get("require_peers", False))
    topics = sorted(name for family, name in groups if family == "msg")
    services = sorted(name for family, name in groups if family == "srv")
    actions = sorted(name for family, name in groups if family == "action")
    return dict(
        topics=topics,
        services=services,
        actions=actions,
        status="error" if incomplete else "fail" if issues else "pass",
        findings=issues,
        exceptions=manual,
        reason="部分端点无法静态核实" if incomplete else "",
        evidence=save(output, "endpoints", raw),
        scope=f"{len(raw)} 条端点记录，识别 {len(topics)} 个话题、{len(services)} 个服务、{len(actions)} 个 Action。核对名称、类型、话题可靠性及持久性，不展开命名空间、重映射或运行条件。",
    )


def launch(root, files, options, output):
    """核对 Python 启动文件中的参数声明、引用和静态默认选项。

    Args:
        root: 工程根目录。
        files: 源码语言映射。
        options: 可选的启动文件范围。
        output: 证据目录。
    """
    names = options.get(
        "files", [name for name in files if name.endswith((".launch.py", "_launch.py"))]
    )
    if not names or any(files.get(name) != "python" for name in names):
        raise CheckError("需要指定扫描范围内的 Python 启动文件")
    issues, manual, records = [], [], {}
    for path in names:
        tree = ast.parse((root / path).read_text())
        if not any(
            isinstance(item, ast.FunctionDef)
            and item.name == "generate_launch_description"
            for item in tree.body
        ):
            issues.append(
                finding(
                    path, 1, "ROS-LAUNCH-ENTRY", "缺少 generate_launch_description 函数"
                )
            )
        aliases = {
            alias.asname or alias.name: alias.name
            for item in ast.walk(tree)
            if isinstance(item, ast.ImportFrom)
            for alias in item.names
        }
        declared = {}
        required = []
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            tag = symbol(call.func)
            tag = aliases.get(tag, tag)
            if tag not in {
                "DeclareLaunchArgument",
                "LaunchConfiguration",
                "SetLaunchConfiguration",
            }:
                continue
            name = literal(
                argument(
                    call, 0, "variable_name" if tag == "LaunchConfiguration" else "name"
                )
            )
            if not name:
                manual.append(
                    dict(file=path, line=call.lineno, reason="动态启动参数名需人工确认")
                )
                continue
            keywords = {kw.arg: kw.value for kw in call.keywords}
            if tag == "LaunchConfiguration":
                fallback = keywords.get("default")
                if fallback is None or (
                    isinstance(fallback, ast.Constant) and fallback.value is None
                ):
                    required.append((name, call.lineno))
                continue
            if tag == "DeclareLaunchArgument":
                if name in declared and declared[name]["kind"] == tag:
                    issues.append(
                        finding(
                            path,
                            call.lineno,
                            "ROS-LAUNCH-DUPLICATE",
                            f"启动参数 {name} 重复声明",
                        )
                    )
                default = literal(keywords.get("default_value"))
                choices = keywords.get("choices")
                if default is not None and isinstance(choices, (ast.List, ast.Tuple)):
                    values = [literal(elem) for elem in choices.elts]
                    if None not in values and default not in values:
                        issues.append(
                            finding(
                                path,
                                call.lineno,
                                "ROS-LAUNCH-DEFAULT",
                                f"{name} 默认值不在选项中",
                            )
                        )
            declared[name] = dict(kind=tag, line=call.lineno)
        for name, line in required:
            if name not in declared:
                issues.append(
                    finding(
                        path,
                        line,
                        "ROS-LAUNCH-UNBOUND",
                        f"{name} 缺少文件内声明或默认值，请核对父级传参",
                    )
                )
        records[path] = dict(declarations=declared, required=required)
    return dict(
        status="error" if manual else "fail" if issues else "pass",
        findings=issues,
        exceptions=manual,
        reason="存在动态启动参数名" if manual else "",
        evidence=save(output, "launch", records),
        scope="逐文件检查启动入口、参数声明、引用及字面量选项；不执行启动脚本，不解析父级传参和条件分支",
    )
