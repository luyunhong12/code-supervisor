"""用 C++ 语法树检查 Doxygen 基本文档，不执行编译或推断契约。"""

import importlib.metadata
import re

from .checks import CHINESE, finding


def nodes(node):
    """深度遍历语法树，返回全部节点。

    Args:
        node: 待遍历的 tree-sitter 语法节点。
    """
    yield node
    for child in node.named_children:
        yield from nodes(child)


def preceding(node, source):
    """读取定义前紧邻的说明，穿过模板、类型声明或单定义链接包装。

    Args:
        node: 待关联文档的函数或类型语法节点。
        source: 原始UTF-8源码字节，用于检查注释间是否存在其他代码。

    Returns:
        紧邻的Doxygen文本；没有匹配说明时为空字符串。
    """
    # 链接声明的直接函数/类型目标就是 body；链接块仍是文档关联边界。
    while node.parent:
        parent = node.parent
        transparent = (
            parent.type == "template_declaration"
            or (
                parent.type in {"declaration", "field_declaration"}
                and parent.child_by_field_name("type") == node
                and parent.child_by_field_name("declarator") is None
            )
            or (
                parent.type == "linkage_specification"
                and node.type != "declaration_list"
            )
        )
        if not transparent:
            break
        node = parent
    previous = node.prev_named_sibling
    comments = []
    end = node.start_byte
    while previous and previous.type == "comment":
        if source[previous.end_byte : end].strip():
            break
        text = previous.text.decode("utf-8")
        if not (text.startswith("/**") or text.startswith("///")):
            break
        if re.search(r"[@\\]file\b", text):
            break
        comments.insert(0, text)
        end = previous.start_byte
        previous = previous.prev_named_sibling
    return "\n".join(comments)


def targets(tree):
    """提取函数声明/定义及有主体的类型，排除函数局部变量声明。

    Args:
        tree: 待提取声明与定义的 tree-sitter 语法树。
    """
    for node in nodes(tree.root_node):
        if node.type in {"class_specifier", "struct_specifier", "enum_specifier"}:
            if node.child_by_field_name("body"):
                yield node
        elif node.type == "function_definition":
            yield node
        elif node.type in {"declaration", "field_declaration"}:
            declarator = node.child_by_field_name("declarator")
            if declarator and declarator.type == "function_declarator":
                parent = node.parent
                while parent and parent.type != "function_definition":
                    parent = parent.parent
                if parent is None:
                    yield node


def protected_regions(tree):
    """收集不得被语法适配改写的注释和字符串字节区间。

    Args:
        tree: 原始或经过等长适配的 tree-sitter C++ 语法树。

    Returns:
        左闭右开的非空字节区间列表，包含普通及原始字符串。
    """
    return [
        (node.start_byte, node.end_byte)
        for node in nodes(tree.root_node)
        if node.type in {"comment", "string_literal", "raw_string_literal"}
    ]


def overlaps_protected(start, end, regions):
    """判断候选区间是否与保护区间重叠；仅边界相接不算重叠。

    Args:
        start: 非空候选区间的起始字节偏移，包含该位置。
        end: 候选区间的结束字节偏移，不包含该位置且大于 start。
        regions: 非空左闭右开保护区间组成的可迭代对象。
    """
    return any(left < end and right > start for left, right in regions)


def qt_parameter_source(source):
    """保留行列位置地移除明确的独立Qt元对象声明，不豁免真实函数。

    仅识别独占行Q_OBJECT和简单READ/NOTIFY属性；复杂宏保持原样并报告
    解析限制。它不是预处理器，也不宣称检查宏展开产生的参数。

    Args:
        source: 原始UTF-8源码字节。

    Returns:
        等长的参数解析输入，原换行位置不变。
    """
    from tree_sitter import Language, Parser
    import tree_sitter_cpp

    tree = Parser(Language(tree_sitter_cpp.language())).parse(source)
    protected = protected_regions(tree)
    pattern = rb"(?m)^[ \t]*(?:Q_OBJECT|Q_PROPERTY\([ \t]*[A-Za-z_]\w*(?:::\w+)*[ \t]+[A-Za-z_]\w*[ \t]+READ[ \t]+[A-Za-z_]\w*[ \t]+NOTIFY[ \t]+[A-Za-z_]\w*[ \t]*\))[ \t]*$"
    result = bytearray(source)
    for match in re.finditer(pattern, source):
        if overlaps_protected(match.start(), match.end(), protected):
            continue
        result[match.start() : match.end()] = b" " * (match.end() - match.start())
    for match in re.finditer(rb"(?m)^[ \t]*(signals)[ \t]*:", source):
        start, end = match.span(1)
        if not overlaps_protected(start, end, protected):
            result[start:end] = b"public "
    return bytes(result)


def cpp_parameter_source(source):
    """适配不声明形参的插件注册和编译器表达式，保留换行与真实函数声明。

    仅处理语法树中明确识别的Gazebo注册调用缺分号、成员指针运算符和
    GNU声明尾部的asm符号名。未知错误保留，不能借此跳过函数签名。

    Args:
        source: 原始UTF-8源码字节。
    """
    from tree_sitter import Language, Parser
    import tree_sitter_cpp

    source = qt_parameter_source(source)
    tree = Parser(Language(tree_sitter_cpp.language())).parse(source)
    edits = []
    protected = protected_regions(tree)
    for match in re.finditer(rb"(?<=[A-Za-z_0-9)])->\*(?=[A-Za-z_])", source):
        if not overlaps_protected(match.start(), match.end(), protected):
            edits.append((match.start(), match.end(), b".  "))
    pending = [tree.root_node]
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        parent = node.parent
        if parent is None:
            continue
        if (
            node.is_missing
            and node.type == ";"
            and parent.type == "expression_statement"
        ):
            call = next(
                (n for n in parent.named_children if n.type == "call_expression"), None
            )
            function = call.child_by_field_name("function") if call else None
            if function and function.text in {
                b"GZ_ADD_PLUGIN",
                b"GZ_ADD_PLUGIN_ALIAS",
                b"GZ_PHYSICS_ADD_PLUGIN",
                b"GZ_SIM_REGISTER_COMPONENT",
            }:
                edits.append((call.end_byte, call.end_byte, b";"))
        elif (node.is_missing, node.type, parent.type) == (
            True,
            "type_identifier",
            "compound_literal_expression",
        ):
            # 用完整语法形状匹配该解析器缺陷，避免分散的冗余短路条件。
            declaration = parent.parent
            if declaration is None:
                continue
            if declaration.type != "optional_parameter_declaration":
                continue
            declared_type = declaration.child_by_field_name("type")
            value = parent.child_by_field_name("value")
            # 锁定语法中这两项都是必需字段；缺失 token 仍以 MISSING 节点表示。
            if declared_type.type not in {"type_identifier", "qualified_identifier"}:
                continue
            if (
                value.type,
                value.text,
                declaration.child_by_field_name("default_value"),
            ) == ("initializer_list", b"{}", parent):
                edits.append((value.start_byte, value.start_byte, declared_type.text))
        elif node.type == "ERROR" and parent.type == "declaration":
            if re.fullmatch(rb"asm\([A-Za-z_]\w*\)", node.text):
                edits.append((node.start_byte, node.end_byte, b" " * len(node.text)))
    for start, end, replacement in sorted(edits, reverse=True):
        source = source[:start] + replacement + source[end:]
    return source


def parse_native(path, source, language=None):
    """按翻译单元语言选取语法，未知头文件优先 C++ 再尝试 C。

    Args:
        path: 相对文件路径。
        source: 原始或预处理后的源码字节。
        language: 编译数据库明确指定的语言。
    """
    from tree_sitter import Language, Parser
    from pathlib import Path

    suffix = Path(path).suffix
    if language == "c" or (language is None and suffix == ".c"):
        import tree_sitter_c

        return Parser(Language(tree_sitter_c.language())).parse(source), "c"
    import tree_sitter_cpp

    tree = Parser(Language(tree_sitter_cpp.language())).parse(source)
    if not language and suffix == ".h" and tree.root_node.has_error:
        alternative, kind = parse_native(path, source, "c")
        if not alternative.root_node.has_error:
            return alternative, kind
    return tree, "c++"


def document_tree(path, source):
    """只对非 C 源文件应用现有的 C++ 文档语法适配。

    Args:
        path: 文件名。
        source: 原始字节。
    """
    if not str(path).endswith(".c"):
        source = cpp_parameter_source(source)
    tree, language = parse_native(path, source)
    if language == "c++" and tree.root_node.has_error:
        # 语法库将自由函数的删除定义解析为缺少操作数的 delete 表达式。
        # 只在文档语法树中遮去该后缀，保留原字节及位置供参数检查核对。
        adapted = bytearray(source)
        for node in nodes(tree.root_node):
            if node.type != "init_declarator" or node.parent.type != "declaration":
                continue
            decl = node.child_by_field_name("declarator")
            value = node.child_by_field_name("value")
            if (
                decl
                and decl.type == "function_declarator"
                and value
                and value.type == "delete_expression"
                and value.has_error
                and re.fullmatch(
                    rb"\s*=\s*delete", source[decl.end_byte : node.end_byte]
                )
            ):
                adapted[decl.end_byte : node.end_byte] = re.sub(
                    rb"\S", b" ", source[decl.end_byte : node.end_byte]
                )
        if adapted != source:
            tree, _ = parse_native(path, bytes(adapted), language)
    return source, tree


def cpp_docs(root, files):
    """检查文件、可解析类型和函数的中文 Doxygen 概述。

    Args:
        root: 项目根目录。
        files: 已选定的 C/C++ 相对路径列表。

    Returns:
        状态与诊断。存在无法解析的文件时为 error，已发现的问题仍保留。
        本检查不替代 Doxygen 官方生成器或编译器，不检查宏展开后的接口、
        参数对应、成员单位及文档真实性；这些进入人工审查。
    """
    issues = []
    errors = []
    count = 0
    for file in files:
        source, tree = document_tree(file, (root / file).read_bytes())
        if tree.root_node.has_error:
            errors.append(file)
        comments = [
            n.text.decode("utf-8") for n in nodes(tree.root_node) if n.type == "comment"
        ]
        documented = any(
            c.startswith(("/**", "///"))
            and re.search(r"[@\\]file\b", c)
            and re.search(r"[@\\]brief\b", c)
            and CHINESE.search(c)
            for c in comments
        )
        if not documented:
            issues.append(
                finding(
                    file, 1, "CPP-FILE", "缺少含中文 @file/@brief 的 Doxygen 文件说明"
                )
            )
        for node in targets(tree):
            count += 1
            doc = preceding(node, source)
            if not doc or not CHINESE.search(doc):
                issues.append(
                    finding(
                        file,
                        node.start_point.row + 1,
                        "CPP-DOC",
                        "类型/函数声明或定义前缺少紧邻的中文 Doxygen 说明",
                    )
                )
            elif doc.startswith("/**") and not re.search(r"[@\\]brief\b", doc):
                issues.append(
                    finding(
                        file,
                        node.start_point.row + 1,
                        "CPP-BRIEF",
                        "Doxygen 块缺少 @brief",
                    )
                )
    return {
        "status": "error" if errors else "fail" if issues else "pass",
        "findings": issues,
        "unparsed_files": errors,
        "definitions": count,
        "version": importlib.metadata.version("tree-sitter-cpp"),
        "scope": "Doxygen 文件和定义概述子集；复杂宏可能无法解析，需人工审查；非官方 Doxygen 完整验证",
    }
