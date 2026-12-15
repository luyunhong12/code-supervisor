"""根据明确指定的 Python 锁表达式检查嵌套持锁顺序。"""

import ast
from graphlib import CycleError, TopologicalSorter

from .checks import finding
from .tasks import CheckError, save


def acquisitions(node, locks, held=()):
    """逐项解析上下文管理器，进入独立函数时清空持锁状态。

    Args:
        node: 当前语法树节点。
        locks: 配置声明的锁名。
        held: 进入节点时已经持有的锁。
    """
    if isinstance(
        node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
    ):
        held = ()
    if isinstance(node, (ast.With, ast.AsyncWith)):
        for item in node.items:
            expr = item.context_expr
            name = ast.unparse(expr)
            if name in locks:
                yield name, expr.lineno, held
                held = (*held, name)
    for child in ast.iter_child_nodes(node):
        yield from acquisitions(child, locks, held)


def check(root, files, options, output):
    """合并同一锁域中的持锁关系，定位潜在循环等待。

    Args:
        root: 项目根目录。
        files: 源码清单。
        options: 参与分析的锁表达式及文件范围。
        output: 证据目录。
    """
    paths = options.get("files", [p for p, lang in files.items() if lang == "python"])
    if (
        not paths
        or len(set(paths)) != len(paths)
        or any(files.get(p) != "python" for p in paths)
    ):
        raise CheckError("files 必须指定范围内不重复的 Python 文件")
    locks = set(options["locks"])
    edges, records, seen = {}, [], set()
    for path in paths:
        for name, line, held in acquisitions(
            ast.parse((root / path).read_bytes()), locks
        ):
            records.append(dict(file=path, line=line, lock=name, held=held))
            seen.add(name)
            for outer in held:
                edges.setdefault((outer, name), (path, line))
    evidence = save(output, "acquisitions", records)
    issues = []
    graph = TopologicalSorter()
    for outer, inner in edges:
        graph.add(inner, outer)
    try:
        graph.prepare()
    except CycleError as exc:
        cycle = exc.args[1]
        for outer, inner in zip(cycle, cycle[1:]):
            path, line = edges[outer, inner]
            issues.append(
                finding(
                    path,
                    line,
                    "LOCK-CYCLE",
                    f"持有 {outer} 时获取 {inner}，可能循环等待 {' → '.join(cycle)}",
                )
            )
    missing = sorted(locks - seen)
    return dict(
        status="error" if missing else "fail" if issues else "pass",
        findings=issues,
        evidence=evidence,
        reason=f"未定位锁的上下文管理器 {', '.join(missing)}" if missing else "",
        scope="仅检查指定名称的 with 和 async with 嵌套顺序，报告首个环；不推断别名、跨函数调用、运行时互斥条件或锁的可重入性",
    )
