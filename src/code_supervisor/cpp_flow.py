"""识别 C++ 类成员类型、局部遮蔽和块级锁的可见范围。"""

import re

from .cpp import nodes


def cpp_scope(node):
    """恢复命名空间与类限定名。

    Args:
        node: 定义或调用节点。
    """
    parts = []
    while node:
        if node.type in {"namespace_definition", "class_specifier", "struct_specifier"}:
            name = node.child_by_field_name("name")
            if name:
                parts.append(name.text.decode())
        node = node.parent
    return "::".join(reversed(parts))


def inner_declarator(node):
    """读取指针或引用包裹的声明，引用子节点可能没有字段名。

    Args:
        node: 外层声明节点。
    """
    child = node.child_by_field_name("declarator")
    if child is None and node.type == "reference_declarator":
        items = [part for part in node.named_children if part.type != "comment"]
        if len(items) == 1:
            return items[0]
    return child


def cpp_name(node):
    """解开指针和引用声明，获取函数名称。

    Args:
        node: 函数定义。
    """
    decl = node.child_by_field_name("declarator")
    while decl and decl.type != "function_declarator":
        decl = inner_declarator(decl)
    if decl:
        name = decl.child_by_field_name("declarator")
        if name:
            return name.text.decode()
    return ""


def owner_name(node):
    """在类内和类外定义中恢复同一限定名。

    Args:
        node: 函数内部节点。
    """
    scope = cpp_scope(node)
    while node and node.type != "function_definition":
        node = node.parent
    if node:
        return "::".join(filter(None, [scope, cpp_name(node).rpartition("::")[0]]))
    return scope


def member_types(node):
    """登记简单字段、原始指针及智能指针的目标类型。

    Args:
        node: 字段声明节点。
    """
    kind = node.child_by_field_name("type")
    if not kind:
        return
    value = re.sub(r"\s+", "", kind.text.decode())
    pointer = re.fullmatch(r"std::(?:unique_ptr|shared_ptr)<([\w:]+)>", value)
    if pointer:
        value = pointer[1]
    for decl in node.children_by_field_name("declarator"):
        while decl and decl.type in {"pointer_declarator", "reference_declarator"}:
            decl = inner_declarator(decl)
        if decl and decl.type == "field_identifier":
            yield (cpp_scope(node), decl.text.decode()), value


def member_call(scope, target, fields, functions):
    """仅绑定已知成员类型的单级对象调用。

    Args:
        scope: 当前类限定名。
        target: 函数表达式。
        fields: 类成员类型索引。
        functions: 选定的函数定义索引。
    """
    match = re.fullmatch(r"(?:this->)?(\w+)(?:\.|->)(\w+)", re.sub(r"\s+", "", target))
    if not match:
        return None
    types = fields.get((scope, match[1]), [])
    if len(types) != 1 or not re.fullmatch(r"[\w:]+", types[0]):
        return None
    namespace = scope.rpartition("::")[0] if not types[0].startswith("::") else ""
    while True:
        full = "::".join(filter(None, [namespace, types[0].lstrip(":"), match[2]]))
        matches = functions.get(full, [])
        if matches:
            return matches[0] if len(matches) == 1 else None
        if not namespace:
            return None
        namespace = namespace.rpartition("::")[0]


def local_names(body):
    """保守跳过可能遮蔽同名成员的局部变量和参数。

    Args:
        body: 当前函数或匿名回调的语句块。
    """
    names = set()
    for node in nodes(body.parent):
        if node.type not in {
            "declaration",
            "parameter_declaration",
            "optional_parameter_declaration",
        }:
            continue
        for decl in node.children_by_field_name("declarator"):
            for child in nodes(decl):
                if child.type == "identifier":
                    names.add(child.text.decode())
                    break
    return names


def field_access(node, owner, fields, local):
    """提取同类成员读取、赋值及自增写入。

    Args:
        node: 标识符节点。
        owner: 当前类。
        fields: 声明索引。
        local: 可能被遮蔽的名称。
    """
    name = node.text.decode()
    if len(fields.get((owner, name), [])) != 1:
        return None
    parent = node.parent
    if node.type == "field_identifier":
        if (
            parent.type != "field_expression"
            or parent.child_by_field_name("argument").type != "this"
        ):
            return None
        node = parent
        parent = node.parent
    elif name in local:
        return None
    while parent.type in {
        "field_expression",
        "subscript_expression",
        "parenthesized_expression",
    }:
        if (
            parent.type == "subscript_expression"
            and parent.child_by_field_name("argument") != node
        ):
            break
        node = parent
        parent = node.parent
    write = parent.type == "update_expression" or (
        parent.type == "assignment_expression"
        and parent.child_by_field_name("left") == node
    )
    return name, write


def guarded_children(block, guards, owner, fields, local):
    """只在声明之后及块结束前识别标准自动加锁守卫。

    Args:
        block: 复合语句。
        guards: 外层持锁记录。
        owner: 所属类限定名。
        fields: 按所属类索引的字段。
        local: 可能与成员同名的局部变量。
    """
    for stmt in block.named_children:
        yield stmt, guards
        if stmt.type == "declaration":
            match = re.fullmatch(
                r"std::(?:lock_guard|scoped_lock)(?:<[^;]+>)?\s+\w+\s*[({]\s*(?:this->)?(\w+)\s*[)}]\s*;",
                stmt.text.decode().strip(),
            )
            if (
                match
                and match[1] not in local
                and len(fields.get((owner, match[1]), [])) == 1
            ):
                guards = (*guards, f"cpp:{owner}::{match[1]}")


def perpetual(node):
    """判断常量无限循环是否缺少显式退出。

    Args:
        node: 待检查语法节点。
    """
    if node.type not in {"while_statement", "for_statement", "do_statement"}:
        return None
    condition = node.child_by_field_name("condition")
    if not condition or condition.text.decode().strip("() \t\n") in {"true", "1"}:
        risk = "无显式退出的循环"
    elif node.type == "while_statement" and re.fullmatch(
        r"\(\s*!\s*[\w:>.\-]+\s*\(\s*\)\s*\)", condition.text.decode()
    ):
        risk = "未见次数或时间上限的重试"
    else:
        return None
    if any(
        child.type
        in {"break_statement", "return_statement", "throw_statement", "goto_statement"}
        for child in nodes(node)
    ):
        return None
    return risk
