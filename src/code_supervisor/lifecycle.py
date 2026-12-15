"""核对 ROS 2 节点入口内的初始化、执行和退出位置。"""

import ast
from collections import defaultdict

from .call_index import SCOPES, enclosing
from .checks import finding
from .cpp import nodes, parse_native
from .ros_graph import sources
from .tasks import CheckError, save


def python_events(path):
    """按词法作用域收集 rclpy 直接调用。

    Args:
        path: Python 节点源码。
    """
    tree = ast.parse(path.read_bytes(), filename=str(path))
    parents = {
        child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
    }
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        target = ast.unparse(node.func)
        if target not in {
            "rclpy.init",
            "rclpy.spin",
            "rclpy.shutdown",
            "rclpy.try_shutdown",
        }:
            continue
        scope = enclosing(node, parents, SCOPES)
        yield scope, node.lineno, node.col_offset, target.split(".")[-1]


def cpp_events(path):
    """按函数收集 rclcpp 直接调用。

    Args:
        path: C++ 节点源码。
    """
    tree, _ = parse_native(path, path.read_bytes())
    if tree.root_node.has_error:
        raise CheckError(f"{path.name} 生命周期语法树不完整")
    for node in nodes(tree.root_node):
        if node.type != "call_expression":
            continue
        target = node.child_by_field_name("function").text.decode().lstrip(":")
        if target not in {"rclcpp::init", "rclcpp::spin", "rclcpp::shutdown"}:
            continue
        scope = node.parent
        while scope and scope.type not in {"function_definition", "lambda_expression"}:
            scope = scope.parent
        yield scope, node.start_point.row + 1, node.start_point.column, target.split(
            "::"
        )[-1]


def lifecycle(root, files, options, output):
    """对指定入口检查初始化、执行和关闭的词法顺序。

    Args:
        root: 项目根目录。
        files: 可选源码清单。
        options: 节点入口文件。
        output: 本次证据目录。
    """
    findings, records, unverified = [], [], []
    for name in sources(files, options):
        scan = python_events if files[name] == "python" else cpp_events
        groups = defaultdict(list)
        for scope, line, column, event in scan(root / name):
            groups[scope].append((line, column, event))
        entries = 0
        for group in groups.values():
            ordered = sorted(group)
            spins = [i for i, (_, _, event) in enumerate(ordered) if event == "spin"]
            if not spins:
                continue
            entries += 1
            records.append(dict(file=name, events=ordered))
            before = [event for _, _, event in ordered[: spins[0]]]
            after = [event for _, _, event in ordered[spins[-1] + 1 :]]
            if not before or before[-1] != "init":
                findings.append(
                    finding(
                        name,
                        ordered[spins[0]][0],
                        "ROS-INIT",
                        "同一入口未见 spin 前有效的直接初始化，请核对上下文",
                    )
                )
            if not any(event in {"shutdown", "try_shutdown"} for event in after):
                findings.append(
                    finding(
                        name,
                        ordered[spins[-1]][0],
                        "ROS-SHUTDOWN",
                        "同一入口最后一次 spin 后未见关闭调用，请核对正常及异常退出路径",
                    )
                )
        if not entries and "files" in options:
            unverified.append(name)
    if not records and not unverified:
        raise CheckError("未找到直接调用 rclpy.spin 或 rclcpp::spin 的节点入口")
    return dict(
        status="error" if unverified else "fail" if findings else "pass",
        findings=findings,
        evidence=save(output, "lifecycle", records),
        reason="指定文件未识别入口 " + ", ".join(unverified) if unverified else "",
        scope="仅检查同一作用域直接调用的源码顺序，不证明分支可达、异常清理、执行器调度或托管节点状态转换",
    )
