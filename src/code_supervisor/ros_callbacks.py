"""追踪 ROS 2 注册点可达的阻塞操作和跨回调字段冲突。"""

import ast
import re
from collections import Counter, defaultdict, deque

from .call_index import CPP, CppIndex, PythonIndex
from .cpp import nodes
from .cpp_flow import owner_name
from .checks import finding
from .ros_graph import sources
from .tasks import CheckError, save
from .translation import preprocess


def unresolved_kind(target):
    """按调用表达式形态归类，不推断库归属或安全性。

    Args:
        target: 未定位实现的调用名称。
    """
    if target == "<动态调用>":
        return "dynamic"
    if target.startswith("<重新绑定>."):
        return "rebound"
    if target.removeprefix("::").startswith("std::"):
        return "std-qualified"
    if target.startswith("RCLCPP_"):
        return "ros-macro-like"
    if "." in target or "->" in target:
        return "attribute"
    if "::" in target:
        return "qualified"
    return "simple"


def protections(guards, locks):
    """保留已识别的 C++ 守卫和配置声明的 Python 保护锁。

    Args:
        guards: 当前可见的上下文。
        locks: 配置的 Python 锁集合。
    """
    return frozenset(key for key in guards if key.startswith("cpp:") or key in locks)


def trace(index, entry, record, fields, locks):
    """广度优先遍历调用图，对同一函数和持锁状态保留一条最短路径。

    Args:
        index: 当前语言的函数索引。
        entry: 入口文件和函数体。
        record: 本次注册的证据。
        fields: 全部注册点的实例字段访问。
        locks: 项目声明的保护锁。
    """
    queue = deque([(entry, [], frozenset())])
    seen = set()
    registration = (record["file"], record["line"], record["ordinal"])
    while queue:
        (path, body), chain, held = queue.popleft()
        key = (path, body, held)
        if key in seen:
            continue
        seen.add(key)
        accesses = []
        for line, target, callee, blocking, guards in index.scan(path, body, accesses):
            site = dict(file=path, line=line, target=target)
            if blocking:
                record["blocking"].append([*chain, site])
            elif callee:
                record["resolved"].append(dict(site, destination=callee[0]))
                queue.append(
                    (callee, [*chain, site], held | protections(guards, locks))
                )
            else:
                record["unresolved"].append(
                    dict(site, category=unresolved_kind(target), via=chain)
                )
        for file, owner, attr, line, write, guards in accesses:
            fields[owner if isinstance(owner, str) else (file, owner), attr].append(
                (registration, line, write, held | protections(guards, locks), file)
            )


def spin_owners(index):
    """关联同一块内直接构造的节点与单线程 spin 调用。

    Args:
        index: 已解析的 C++ 源码索引。
    """
    for functions in index.functions.values():
        for path, body in functions:
            for call in nodes(body):
                if (
                    call.type != "call_expression"
                    or call.child_by_field_name("function").text != b"rclcpp::spin"
                ):
                    continue
                args = call.child_by_field_name("arguments").named_children
                if len(args) != 1 or args[0].type != "identifier":
                    continue
                owner = constructed_node(call, args[0].text)
                if owner:
                    yield path, owner, call.start_point.row + 1


def constructed_node(call, name):
    """沿语句块向前查找构造，遇到同名声明或重新赋值时停止。

    Args:
        call: spin 调用。
        name: 节点变量名。
    """
    current = call
    while current.parent and current.parent.type in {
        "expression_statement",
        "compound_statement",
        "if_statement",
    }:
        if current.parent.type == "if_statement":
            condition = current.parent.child_by_field_name("condition")
            if not condition or any(
                part.type == "identifier" and part.text == name
                for part in nodes(condition)
            ):
                return None
        if current.parent.type == "compound_statement":
            prior = current.prev_named_sibling
            while prior:
                if prior.type != "comment" and re.search(
                    rb"\b" + re.escape(name) + rb"\b", prior.text
                ):
                    if prior.type != "declaration":
                        return None
                    match = re.fullmatch(
                        rb"auto\s+"
                        + re.escape(name)
                        + rb"\s*=\s*std::make_shared<([\w:]+)>\s*\(.*\)\s*;",
                        prior.text,
                        re.S,
                    )
                    return match[1].decode() if match else None
                prior = prior.prev_named_sibling
        current = current.parent
    return None


def default_group(node, kind):
    """只接受直接继承 Node 且使用默认组的当前实例回调。

    Args:
        node: 注册调用。
        kind: 注册方法。
    """
    target = node.child_by_field_name("function").text.decode().removeprefix("this->")
    args = [
        arg
        for arg in node.child_by_field_name("arguments").named_children
        if arg.type != "comment"
    ]
    if target.split("<")[0] != kind or len(args) != CPP[kind] + 1:
        return None
    captures = args[CPP[kind]].child_by_field_name("captures")
    if not captures or not re.fullmatch(rb"\[\s*this\s*\]", captures.text):
        return None
    parent = node.parent
    while parent and parent.type not in {"class_specifier", "struct_specifier"}:
        parent = parent.parent
    if not parent:
        return None
    bases = [
        child.text
        for child in parent.named_children
        if child.type == "base_class_clause"
    ]
    if re.fullmatch(rb":\s*public\s+rclcpp::Node", b"".join(bases)):
        return owner_name(node)
    return None


def shared_reviews(fields, schedules, serialized, static_fields):
    """列出不同注册点无共同保护锁且至少一方写入的首对访问。

    Args:
        fields: 按源码、类和字段分组的访问明细。
        schedules: 可定位的节点与默认组。
        serialized: 记录已识别的串行回调访问。
        static_fields: 跨节点实例共享的静态数据成员。
    """
    for (owner, attr), accesses in fields.items():
        label = (
            f"{owner}::{attr}"
            if isinstance(owner, str)
            else f"第 {owner[1]} 行类的 self.{attr}"
        )
        evidence = {}
        for first, line, write, held, path in accesses:
            if not write:
                continue
            schedule = schedules.get(first)
            for second, location, _, guards, other_path in accesses:
                if first == second or held.intersection(guards):
                    continue
                if (
                    schedule
                    and (owner, attr) not in static_fields
                    and schedule[0] == owner
                    and schedules.get(second) == schedule
                ):
                    pair = tuple(sorted((first[2], second[2])))
                    evidence[pair] = dict(
                        field=label,
                        registrations=list(pair),
                        spin_line=schedule[1],
                        file=first[0],
                        reason="rclcpp::spin 与同一节点默认互斥回调组，仅覆盖这两个注册点",
                    )
                    continue
                yield dict(
                    file=path,
                    line=line,
                    rule="ROS-SHARED",
                    reason=f"人工核对 {label}，注册点 {first[0]}:{first[1]} 写入，与 {second[0]}:{second[1]} 在 {other_path}:{location} 的访问未见共同保护锁，请确认执行器和回调组是否允许并发",
                )
                break
            else:
                continue
            break
        else:
            serialized.extend(evidence.values())


def callbacks(root, files, options, output):
    """按注册点分析潜在阻塞及共享访问风险。

    Args:
        root: 被检查的工程目录。
        files: 扫描范围。
        options: 可选源码列表和保护锁。
        output: 证据目录。
    """
    paths = sources(files, options)
    records, issues, manual = [], [], []
    fields = defaultdict(list)
    unparsed = []
    locks = frozenset(options.get("guard_locks", []))
    native = [path for path in paths if files[path] == "cpp"]
    expanded, compilation = preprocess(root, native, options, output)
    cpp = CppIndex(root, native, expanded)
    spins = {(path, owner): line for path, owner, line in spin_owners(cpp)}
    schedules = {}
    serialized = []
    for index in (
        PythonIndex(root, [path for path in paths if files[path] == "python"]),
        cpp,
    ):
        unparsed.extend(index.unparsed)
        for position, (path, line, kind, entry) in enumerate(index.callbacks()):
            record = dict(
                file=path,
                line=line,
                registration=kind,
                ordinal=len(records) + 1,
                blocking=[],
                resolved=[],
                unresolved=[],
            )
            records.append(record)
            if index is cpp:
                owner = default_group(cpp.registrations[position][1], kind)
                if (path, owner) in spins:
                    schedules[path, line, record["ordinal"]] = (
                        owner,
                        spins[path, owner],
                    )
            if not entry:
                manual.append(
                    dict(
                        file=path, line=line, reason=f"{kind} 回调无法定位，需人工确认"
                    )
                )
                record["blocking"] = None
                continue
            record["entry"] = entry[0]
            if isinstance(entry[1], ast.Attribute):
                record["builtin_callback"] = ast.unparse(entry[1])
                manual.append(
                    dict(
                        file=path,
                        line=line,
                        reason="列表 append 回调需人工确认消费速度和队列上限",
                        rule="ROS-LIST",
                    )
                )
            trace(index, entry, record, fields, locks)
            for site in record["unresolved"]:
                if site["target"] == "<动态调用>":
                    manual.append(
                        dict(
                            file=site["file"],
                            line=site["line"],
                            rule="ROS-DYNAMIC",
                            reason=f"{path}:{line} 注册的回调含动态调用，需核对运行时目标及阻塞行为",
                        )
                    )
            for chain in record["blocking"]:
                site = chain[-1]
                message = (
                    f"{path}:{line} 注册的 {kind} 回调经 "
                    + " → ".join(call["target"] for call in chain)
                    + " 可能阻塞执行器，请核对等待时限和调度方式"
                )
                issues.append(
                    dict(
                        finding(site["file"], site["line"], "ROS-BLOCKING", message),
                        call_chain=chain,
                    )
                )
    if not records and not unparsed:
        raise CheckError("未找到可检查的 ROS 回调注册点")
    errors = []
    if any(row["blocking"] is None for row in records):
        errors.append("部分回调无法解析")
    if unparsed:
        errors.append(f"{len(unparsed)} 个源码文件语法树不完整，调用关系仅供复核")
    manual.extend(shared_reviews(fields, schedules, serialized, cpp.static_fields))
    resolved = sum(len(row["resolved"]) for row in records)
    blocked = sum(len(row["blocking"] or []) for row in records)
    sites = [site for row in records for site in row["unresolved"]]
    unresolved = len(sites)
    categories = Counter(site["category"] for site in sites)
    locations = {(site["file"], site["line"], site["target"]) for site in sites}
    return dict(
        status="error" if errors else "fail" if issues else "pass",
        findings=issues,
        exceptions=manual,
        reason="，".join(errors),
        unparsed_files=sorted(unparsed),
        evidence=save(output, "callbacks", records),
        serialized_accesses=serialized,
        languages=cpp.languages,
        compilation=compilation,
        calls=dict(resolved=resolved, blocking=blocked, unresolved=unresolved),
        unresolved_categories=dict(sorted(categories.items())),
        unresolved_locations=len(locations),
        scope=f"共 {len(records)} 个回调注册点，{resolved} 个已展开调用，{blocked} 个潜在阻塞点，{unresolved} 个未展开调用（含外部库，按文件、行和目标去重后 {len(locations)} 处），仅跟踪可静态定位的实现，仅识别直接构造节点的 rclcpp::spin 与默认互斥组，不推断独立线程、宏或动态分派",
    )
