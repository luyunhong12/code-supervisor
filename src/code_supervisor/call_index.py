"""静态索引 Python 与 C++ 调用点，保留无法唯一确定的目标。"""

import ast
from collections import defaultdict
from pathlib import PurePosixPath
import re

from .cpp import nodes, parse_native
from .cpp_flow import (
    cpp_scope,
    cpp_name,
    owner_name,
    member_types,
    member_call,
    field_access,
    guarded_children,
    local_names,
    perpetual,
)
from .ros_graph import argument, symbol

PYTHON = {"create_timer": 1, "create_subscription": 2, "create_service": 2}
CPP = {"create_wall_timer": 1, "create_subscription": 2, "create_service": 1}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = (*FUNCTIONS, ast.ClassDef, ast.Lambda, ast.Module)


def enclosing(node, parents, kinds):
    """定位最近的词法作用域。

    Args:
        node: 表达式或声明。
        parents: 子节点到父节点的索引。
        kinds: 要查找的作用域类型。
    """
    while node in parents:
        node = parents[node]
        if isinstance(node, kinds):
            return node
    return None


class PythonIndex:
    """按词法作用域、类和显式导入建立项目函数索引。"""

    def __init__(self, root, paths):
        """解析选定文件，避免执行导入。

        Args:
            root: 工程根目录。
            paths: 范围内 Python 文件。
        """
        self.parents = {}
        self.functions = defaultdict(list)
        self.classes = defaultdict(list)
        self.imports = defaultdict(list)
        self.modules = defaultdict(list)
        self.trees = {}
        self.assigned = set()
        self.registrations = []
        self.unparsed = []
        for path in paths:
            try:
                tree = ast.parse((root / path).read_bytes(), filename=path)
            except (SyntaxError, UnicodeError):
                self.unparsed.append(path)
                continue
            self.trees[path] = tree
            parts = PurePosixPath(path).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            for start in range(len(parts)):
                self.modules[".".join(parts[start:])].append(path)
            self.parents.update(
                (child, node)
                for node in ast.walk(tree)
                for child in ast.iter_child_nodes(node)
            )
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    self.assigned.add((enclosing(node, self.parents, SCOPES), node.id))
                elif isinstance(node, ast.ClassDef):
                    self.classes[
                        enclosing(node, self.parents, SCOPES), node.name
                    ].append(node)
                elif isinstance(node, FUNCTIONS):
                    self.functions[
                        enclosing(node, self.parents, SCOPES), node.name
                    ].append((path, node))
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    scope = enclosing(node, self.parents, SCOPES)
                    for alias in node.names:
                        if isinstance(node, ast.Import):
                            key = alias.asname or alias.name.split(".")[0]
                            value = alias.name if alias.asname else key
                        else:
                            prefix = []
                            if node.level:
                                prefix = list(PurePosixPath(path).parts[: -node.level])
                            value = ".".join(
                                filter(None, [*prefix, node.module, alias.name])
                            )
                            key = alias.asname or alias.name
                        self.imports[scope, key].append(value)
                elif isinstance(node, ast.Call) and symbol(node.func) in PYTHON:
                    self.registrations.append((path, node))

    def class_method(self, target):
        """解析跨模块的显式静态方法或类方法，拒绝同名模块、动态装饰和重绑定。

        Args:
            target: 已展开导入别名的类方法限定名。
        """
        owner, _, method = target.rpartition(".")
        seen = set()
        while owner and owner not in seen and not self.modules.get(owner):
            seen.add(owner)
            module, _, name = owner.rpartition(".")
            paths = self.modules.get(module, [])
            if len(paths) != 1:
                break
            key = (self.trees[paths[0]], name)
            classes = self.classes.get(key, [])
            aliases = self.imports.get(key, [])
            if (
                key in self.assigned
                or self.functions.get(key)
                or len(classes) + len(aliases) != 1
            ):
                break
            if aliases:
                owner = aliases[0]
                continue
            cls = classes[0]
            key = (cls, method)
            matches = self.functions.get(key, [])
            if (
                cls.decorator_list
                or key in self.assigned
                or self.imports.get(key)
                or len(matches) != 1
            ):
                break
            decorators = matches[0][1].decorator_list
            if (
                len(decorators) == 1
                and isinstance(decorators[0], ast.Name)
                and decorators[0].id in {"staticmethod", "classmethod"}
            ):
                return owner + "." + method, matches[0]
            break
        return target, None

    def exported(self, target):
        """沿显式模块重导出查找唯一定义，遇到循环、重绑定或歧义即停止。

        Args:
            target: 已展开当前作用域别名的限定名。
        """
        seen = set()
        while target not in seen:
            seen.add(target)
            module, _, name = target.rpartition(".")
            paths = self.modules.get(module, [])
            if not paths:
                return self.class_method(target)
            if len(paths) != 1:
                break
            scope = self.trees[paths[0]]
            key = (scope, name)
            matches = self.functions.get(key, [])
            aliases = self.imports.get(key, [])
            if (
                key in self.assigned
                or self.classes.get(key)
                or len(matches) + len(aliases) != 1
            ):
                break
            if matches:
                return target, matches[0]
            target = aliases[0]
        return target, None

    def builtin_getattr(self, expr):
        """只接受未见同名绑定且方法名为常量的当前实例查找。

        Args:
            expr: 可能用于取得回调的调用表达式。
        """
        if (
            not isinstance(expr.func, ast.Name)
            or expr.func.id != "getattr"
            or len(expr.args) != 2
            or expr.keywords
        ):
            return None
        obj, name = expr.args
        if (
            not isinstance(obj, ast.Name)
            or obj.id not in {"self", "cls"}
            or not isinstance(name, ast.Constant)
            or not isinstance(name.value, str)
            or not name.value.isidentifier()
        ):
            return None
        scope = enclosing(expr, self.parents, SCOPES)
        while scope:
            key = (scope, "getattr")
            if key in self.assigned or key in self.functions or key in self.imports:
                return None
            if isinstance(scope, (*FUNCTIONS, ast.Lambda)) and any(
                arg.arg == "getattr"
                for arg in ast.walk(scope.args)
                if isinstance(arg, ast.arg)
            ):
                return None
            scope = enclosing(scope, self.parents, SCOPES)
        return f"{obj.id}.{name.value}"

    def resolve(self, path, expr):
        """返回展开别名后的调用名和唯一可达定义。

        Args:
            path: 当前文件。
            expr: 被调用对象。
        """
        if isinstance(expr, ast.Lambda):
            return "lambda", (path, expr)
        if isinstance(expr, (ast.Name, ast.Attribute)):
            target = ast.unparse(expr)
        else:
            target = self.builtin_getattr(expr) if isinstance(expr, ast.Call) else None
            if not target:
                return "<动态调用>", None
        head, _, tail = target.partition(".")
        if head in {"self", "cls"}:
            owner = enclosing(expr, self.parents, ast.ClassDef)
            matches = self.functions.get((owner, tail), [])
            return target, matches[0] if len(matches) == 1 else None
        scope = enclosing(expr, self.parents, SCOPES)
        while scope:
            if not isinstance(scope, ast.ClassDef):
                if (scope, head) in self.assigned:
                    return "<重新绑定>." + target, None
                if isinstance(scope, (*FUNCTIONS, ast.Lambda)) and any(
                    arg.arg == head
                    for arg in (
                        *scope.args.args,
                        *scope.args.posonlyargs,
                        *scope.args.kwonlyargs,
                    )
                ):
                    break
                matches = self.functions.get((scope, head), [])
                aliases = self.imports.get((scope, head), [])
                if self.classes.get((scope, head)):
                    break
                if matches or aliases:
                    if len(matches) + len(aliases) != 1:
                        break
                    if matches:
                        return target, matches[0] if not tail else None
                    target = aliases[0] + ("." + tail if tail else "")
                    return self.exported(target)
            scope = enclosing(scope, self.parents, SCOPES)
        return target, None

    def list_callback(self, call, expr):
        """仅识别同块上一句新建空列表后直接绑定的 append。

        Args:
            call: 注册表达式。
            expr: 回调实参。
        """
        if not isinstance(expr, ast.Attribute) or expr.attr != "append":
            return None
        statement = self.parents.get(call)
        if not isinstance(statement, ast.Expr):
            return None
        block = getattr(self.parents.get(statement), "body", None)
        if (
            not isinstance(block, list)
            or statement not in block
            or not block.index(statement)
        ):
            return None
        previous = block[block.index(statement) - 1]
        if (
            not isinstance(previous, ast.Assign)
            or len(previous.targets) != 1
            or not isinstance(previous.value, ast.List)
            or previous.value.elts
        ):
            return None
        target = ast.unparse(previous.targets[0])
        if ast.unparse(expr.value) != target or not re.fullmatch(
            r"(?:self\.)?\w+", target
        ):
            return None
        if any(
            isinstance(child, (ast.Call, ast.NamedExpr, ast.Await))
            for child in ast.walk(call)
            if child is not call
        ):
            return None
        return expr

    def callbacks(self):
        """枚举回调注册与入口。"""
        for path, node in self.registrations:
            kind = symbol(node.func)
            expr = argument(node, PYTHON[kind], "callback")
            bound = (
                self.list_callback(node, expr)
                if kind == "create_subscription"
                else None
            )
            yield path, node.lineno, kind, (
                (path, bound) if bound else self.resolve(path, expr)[1]
            )

    def writes(self, node):
        """辨别字段赋值、下标写入和常见容器修改。

        Args:
            node: 当前实例属性节点。
        """
        parent = self.parents.get(node)
        while isinstance(parent, ast.Subscript) and parent.value is node:
            node = parent
            parent = self.parents.get(node)
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            return True
        if isinstance(parent, ast.Attribute) and parent.attr in {
            "add",
            "append",
            "extend",
            "clear",
            "pop",
            "remove",
            "update",
            "insert",
            "discard",
            "setdefault",
            "sort",
            "reverse",
        }:
            call = self.parents.get(parent)
            return isinstance(call, ast.Call) and call.func is parent
        return False

    def scan(self, path, body, accesses):
        """枚举直接调用和当前实例字段访问，跳过未调用的嵌套定义。

        Args:
            path: 源文件。
            body: 回调或被调用函数。
            accesses: 本次收集的字段访问。
        """
        if isinstance(body, ast.Attribute):
            owner = enclosing(body, self.parents, ast.ClassDef)
            if owner and isinstance(body.value, ast.Attribute):
                accesses.append(
                    (path, owner.lineno, body.value.attr, body.lineno, True, ())
                )
            return
        stack = [
            (item, ())
            for item in ([body.body] if isinstance(body, ast.Lambda) else body.body)
        ]
        while stack:
            node, guards = stack.pop()
            if isinstance(node, SCOPES):
                continue
            if isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    stack.append((item.context_expr, guards))
                guards = guards + tuple(
                    ast.unparse(item.context_expr) for item in node.items
                )
                stack.extend((child, guards) for child in node.body)
                continue
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
            ):
                owner = enclosing(node, self.parents, ast.ClassDef)
                if owner:
                    accesses.append(
                        (
                            path,
                            owner.lineno,
                            node.attr,
                            node.lineno,
                            self.writes(node),
                            guards,
                        )
                    )
            if isinstance(node, ast.While) and not any(
                isinstance(item, (ast.Break, ast.Return, ast.Raise))
                for item in ast.walk(node)
            ):
                if isinstance(node.test, ast.Constant) and node.test.value is True:
                    yield node.lineno, "无显式退出的循环", None, True, guards
                if (
                    isinstance(node.test, ast.UnaryOp)
                    and isinstance(node.test.op, ast.Not)
                    and isinstance(node.test.operand, ast.Call)
                    and not node.test.operand.args
                    and not node.test.operand.keywords
                ):
                    yield node.lineno, "未见次数或时间上限的重试", None, True, guards
            if isinstance(node, ast.Call):
                target, callee = self.resolve(path, node.func)
                if (
                    callee
                    and isinstance(callee[1], ast.AsyncFunctionDef)
                    and not isinstance(self.parents.get(node), ast.Await)
                ):
                    yield node.lineno, target, None, False, guards
                    continue
                blocked = target in {
                    "time.sleep",
                    "subprocess.run",
                    "subprocess.call",
                    "subprocess.check_call",
                    "subprocess.check_output",
                    "input",
                    "os.system",
                } or target.split(".")[-1] in {
                    "join",
                    "wait_for_service",
                    "wait_for_server",
                    "spin_until_future_complete",
                }
                if (
                    target.endswith(".wait")
                    and (
                        not node.args
                        and not node.keywords
                        or (
                            len(node.args) == 1
                            and isinstance(node.args[0], ast.Constant)
                            and node.args[0].value is None
                        )
                        or any(
                            key.arg == "timeout"
                            and isinstance(key.value, ast.Constant)
                            and key.value.value is None
                            for key in node.keywords
                        )
                    )
                    and not isinstance(self.parents.get(node), ast.Await)
                ):
                    blocked = True
                if target in {"os.path.join", "str.join", "bytes.join"} or (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Constant)
                ):
                    blocked = False
                yield node.lineno, target, callee, blocked and not callee, guards
            stack.extend((child, guards) for child in ast.iter_child_nodes(node))


class CppIndex:
    """按限定名称关联 C++ 普通函数、成员函数及内联回调。"""

    def __init__(self, root, paths, expanded=None):
        """建立所选源码的定义索引。

        Args:
            root: 工程根目录。
            paths: C++ 源码路径。
            expanded: 按源文件恢复行号后的预处理输入。
        """
        self.functions = defaultdict(list)
        self.registrations = []
        self.unparsed = []
        self.fields = defaultdict(list)
        self.static_fields = set()
        self.languages = {}
        for path in paths:
            if expanded and path in expanded:
                lang, data = expanded[path]
            else:
                lang, data = None, (root / path).read_bytes()
            tree, self.languages[path] = parse_native(path, data, lang)
            if tree.root_node.has_error:
                self.unparsed.append(path)
                continue
            for node in nodes(tree.root_node):
                if node.type == "field_declaration":
                    for key, value in member_types(node):
                        self.fields[key].append(value)
                        if any(
                            child.type == "storage_class_specifier"
                            and child.text == b"static"
                            for child in node.named_children
                        ):
                            self.static_fields.add(key)
                if node.type == "function_definition":
                    name = cpp_name(node)
                    if name and node.child_by_field_name("body"):
                        full = "::".join(filter(None, [cpp_scope(node), name]))
                        self.functions[full].append(
                            (path, node.child_by_field_name("body"))
                        )
                if node.type == "call_expression":
                    target = node.child_by_field_name("function").text.decode()
                    match = re.search(
                        r"(?:^|::|->|\.)(create_\w+)(?:\s*<.*>)?$", target, re.S
                    )
                    if match and match[1] in CPP:
                        self.registrations.append((path, node, match[1]))

    def resolve(self, node, target):
        """按由内到外的词法顺序查找唯一定义。

        Args:
            node: 调用所在位置。
            target: 调用名称。
        """
        scope = owner_name(node)
        if "." in target or "->" in target.removeprefix("this->"):
            return member_call(scope, target, self.fields, self.functions)
        name = target.removeprefix("this->")
        if name.startswith("::"):
            scope = ""
            name = name[2:]
        parts = scope.split("::") if scope else []
        for length in range(len(parts), -1, -1):
            full = "::".join([*parts[:length], name])
            matches = self.functions.get(full, [])
            if matches:
                return matches[0] if len(matches) == 1 else None
            if target.startswith("this->"):
                break
        return None

    def callbacks(self):
        """返回内联或具名回调实现。"""
        for path, node, kind in self.registrations:
            args = [
                arg
                for arg in node.child_by_field_name("arguments").named_children
                if arg.type != "comment"
            ]
            index = CPP[kind]
            body = None
            if len(args) > index:
                arg = args[index]
                if arg.type == "lambda_expression":
                    body = (path, arg.child_by_field_name("body"))
                else:
                    if arg.type == "call_expression" and arg.child_by_field_name(
                        "function"
                    ).text in {b"std::bind", b"std::bind_front"}:
                        bound = [
                            item
                            for item in arg.child_by_field_name(
                                "arguments"
                            ).named_children
                            if item.type != "comment"
                        ]
                        if bound:
                            arg = bound[0]
                    if arg.type == "pointer_expression" and arg.text.startswith(b"&"):
                        arg = arg.child_by_field_name("argument")
                    if arg.type in {"identifier", "qualified_identifier"}:
                        body = self.resolve(arg, arg.text.decode())
            yield path, node.start_point.row + 1, kind, body

    def scan(self, path, body, accesses):
        """枚举 C++ 函数体直接调用，不执行嵌套 lambda。

        Args:
            path: 当前文件。
            body: 待分析的语句块。
            accesses: 直接成员读写和持锁证据。
        """
        owner = owner_name(body)
        local = local_names(body)
        stack = [(body, ())]
        while stack:
            node, guards = stack.pop()
            if node.type == "compound_statement":
                stack.extend(guarded_children(node, guards, owner, self.fields, local))
                continue
            if node.type in {"identifier", "field_identifier"}:
                access = field_access(node, owner, self.fields, local)
                if access:
                    attr, write = access
                    accesses.append(
                        (path, owner, attr, node.start_point.row + 1, write, guards)
                    )
            loop = perpetual(node)
            if loop:
                yield node.start_point.row + 1, loop, None, True, guards
            if node.type in {
                "lambda_expression",
                "function_definition",
                "class_specifier",
                "struct_specifier",
            }:
                continue
            if node.type == "call_expression":
                target = node.child_by_field_name("function").text.decode()
                head = re.split(r"->|\.", target)[0]
                callee = None if head in local else self.resolve(node, target)
                blocked = re.search(
                    r"(?:^|::|->|\.)(?:sleep|sleep_for|sleep_until|usleep|nanosleep|clock_nanosleep|pthread_join|join|wait|wait_for|wait_until|wait_for_service|wait_for_action_server|spin_until_future_complete)$",
                    target,
                )
                yield node.start_point.row + 1, target, callee, bool(
                    blocked
                ) and not callee, guards
            stack.extend((child, guards) for child in node.named_children)
