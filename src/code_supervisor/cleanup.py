"""检查 Python 局部文件句柄的异常退出路径和静默吞掉的宽泛异常。"""

import ast

from .checks import finding
from .tasks import selected_files


def closes(statement, name):
    """识别无条件调用的同名局部变量关闭操作。

    Args:
        statement: 语句节点。
        name: 资源变量。
    """
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Call)
        and not statement.value.args
        and not statement.value.keywords
        and ast.unparse(statement.value.func) == name + ".close"
    )


def protected(statement, name):
    """判断获取后的紧邻语句是否接管、交出或释放资源。

    Args:
        statement: 紧跟获取操作的语句。
        name: 局部文件句柄变量。
    """
    if isinstance(statement, (ast.Try, ast.TryStar)):
        for item in statement.finalbody:
            if not isinstance(item, ast.Pass):
                return closes(item, name)
        return False
    if isinstance(statement, ast.With):
        return ast.unparse(statement.items[0].context_expr) == name
    if isinstance(statement, ast.Return):
        return isinstance(statement.value, ast.Name) and statement.value.id == name
    return closes(statement, name)


def inspect_block(path, block):
    """识别缺少结构化清理的局部句柄赋值。

    Args:
        path: 源文件名。
        block: 同级语句列表。
    """
    for index, stmt in enumerate(block):
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
        elif isinstance(stmt, ast.AnnAssign):
            target = stmt.target
        else:
            continue
        if not isinstance(target, ast.Name) or not isinstance(stmt.value, ast.Call):
            continue
        if ast.unparse(stmt.value.func) not in {"open", "io.open", "builtins.open"}:
            continue
        if index + 1 < len(block) and protected(block[index + 1], target.id):
            continue
        yield finding(
            path,
            stmt.lineno,
            "PY-CLEANUP",
            f"{target.id} 打开后未见立即接管，异常或提前返回可能跳过关闭，请使用 with 或 try/finally",
        )


def catches_all(expr):
    """识别裸捕获、内置宽泛异常和包含这些异常的嵌套元组。

    Args:
        expr: 异常类型表达式，裸捕获为 None。
    """
    if isinstance(expr, ast.Tuple):
        return any(catches_all(item) for item in expr.elts)
    return expr is None or ast.unparse(expr) in {
        "Exception",
        "BaseException",
        "builtins.Exception",
        "builtins.BaseException",
    }


def cleanup(root, files, options, output):
    """检查文件获取与异常处理的局部语法模式。

    Args:
        root: 工程目录。
        files: 扫描清单。
        options: 可选的文件范围。
        output: 本次报告目录。
    """
    issues = []
    for path in selected_files(root, files, options, "python"):
        tree = ast.parse((root / path).read_bytes(), filename=path)
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and catches_all(node.type):
                if all(
                    isinstance(stmt, ast.Pass)
                    or (
                        isinstance(stmt, ast.Expr)
                        and isinstance(stmt.value, ast.Constant)
                        and stmt.value.value is Ellipsis
                    )
                    for stmt in node.body
                ):
                    issues.append(
                        finding(
                            path,
                            node.lineno,
                            "PY-SILENT-EXCEPT",
                            "宽泛异常被静默忽略，请限定预期异常并保留诊断或重新抛出",
                        )
                    )
            for _, block in ast.iter_fields(node):
                if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
                    issues.extend(inspect_block(path, block))
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        scope="仅识别直接 open 赋值后的局部清理模式与空宽泛异常处理，不推断跨函数所有权、别名和所有控制流分支",
    )
