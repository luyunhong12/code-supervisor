"""追踪 ROS 2 注册点可达的阻塞操作和跨回调字段冲突。"""

import ast
from collections import Counter, defaultdict, deque

from .call_index import CppIndex, PythonIndex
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


def shared_reviews(fields):
    """列出不同注册点无共同保护锁且至少一方写入的首对访问。

    Args:
        fields: 按源码、类和字段分组的访问明细。
    """
    for (owner, attr), accesses in fields.items():
        label = (
            f"{owner}::{attr}"
            if isinstance(owner, str)
            else f"第 {owner[1]} 行类的 self.{attr}"
        )
        for first, line, write, held, path in accesses:
            if not write:
                continue
            other = next(
                (
                    item
                    for item in accesses
                    if item[0] != first and not held.intersection(item[3])
                ),
                None,
            )
            if other:
                second, location, _, _, other_path = other
                yield dict(
                    file=path,
                    line=line,
                    rule="ROS-SHARED",
                    reason=f"人工核对 {label}，注册点 {first[0]}:{first[1]} 写入，与 {second[0]}:{second[1]} 在 {other_path}:{location} 的访问未见共同保护锁，请确认执行器和回调组是否允许并发",
                )
                break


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
    for index in (
        PythonIndex(root, [path for path in paths if files[path] == "python"]),
        cpp,
    ):
        unparsed.extend(index.unparsed)
        for path, line, kind, entry in index.callbacks():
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
    manual.extend(shared_reviews(fields))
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
        languages=cpp.languages,
        compilation=compilation,
        calls=dict(resolved=resolved, blocking=blocked, unresolved=unresolved),
        unresolved_categories=dict(sorted(categories.items())),
        unresolved_locations=len(locations),
        scope=f"共 {len(records)} 个回调注册点，{resolved} 个已展开调用，{blocked} 个潜在阻塞点，{unresolved} 个未展开调用（含外部库，按文件、行和目标去重后 {len(locations)} 处），仅跟踪可静态定位的实现，不推断宏、动态分派和执行器调度",
    )
