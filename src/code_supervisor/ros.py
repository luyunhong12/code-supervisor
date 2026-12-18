"""对显式 ROS 2 包清单、包内接口及工作空间依赖进行静态核对。"""

from graphlib import CycleError, TopologicalSorter
import re
from xml.etree import ElementTree

from .checks import finding
from .config import inside, walk
from .tasks import CheckError, save


def field_issues(path, lines):
    """按消息、服务或动作的各段分别检查重复字段和声明形状。

    Args:
        path: 工程内接口路径。
        lines: 去掉行注释后的内容。
    """
    names = set()
    for number, text in enumerate(lines, 1):
        if not text:
            continue
        if text == "---":
            names.clear()
            continue
        match = re.fullmatch(
            r"([a-zA-Z][\w/]*(?:<=\d+)?(?:\[(?:<=)?\d*\])?)\s+([A-Za-z]\w*)(?:\s*=.*|\s+.*)?",
            text,
        )
        if not match:
            yield finding(
                path,
                number,
                "ROS-FIELD",
                "无法识别接口字段，需核对类型、名称和数组声明",
            )
            continue
        if re.search(r"(?:<=0+(?:\[|$)|\[(?:<=)?0+\]$)", match[1]):
            yield finding(
                path,
                number,
                "ROS-FIELD-BOUND",
                "固定数组长度和序列或字符串上限须大于零",
            )
        name = match[2]
        if name in names:
            yield finding(
                path, number, "ROS-FIELD-DUPLICATE", f"同一接口分段重复声明 {name}"
            )
        names.add(name)


def compare_interfaces(root, baseline, snapshot):
    """逐个比对已登记的接口，允许增加新接口。

    Args:
        root: 工程目录。
        baseline: 参考快照相对路径。
        snapshot: 当前包名和接口路径对应的声明。
    """
    from .runtime_contracts import read_json

    path = inside(root, baseline)
    if not path.is_file() or baseline.startswith("/") or (root / baseline).is_symlink():
        raise CheckError("接口基线需要工程内的普通文件")
    expected = read_json(path)
    if not isinstance(expected, dict) or not expected:
        raise CheckError("接口基线需要非空映射")
    for key, lines in expected.items():
        if (
            not key.strip()
            or not isinstance(lines, list)
            or any(not isinstance(line, str) or not line.strip() for line in lines)
        ):
            raise CheckError("接口声明基线格式无效")
        if key not in snapshot:
            yield finding("", 1, "ROS-INTERFACE-REMOVED", f"接口已删除 {key}")
        elif lines != snapshot[key]:
            yield finding("", 1, "ROS-INTERFACE-CHANGED", f"接口声明已改变 {key}")


def interfaces(root, folder, cmake, issues, snapshot, package):
    """检查简单字面量接口登记、文件存在性和请求响应分段。

    Args:
        root: 工程根目录。
        folder: 当前包路径。
        cmake: 去除行注释后的构建文本。
        issues: 需要追加的错误列表。
        snapshot: 用于保存接口声明的映射。
        package: 包名。
    """
    name = (folder / "CMakeLists.txt").relative_to(root).as_posix()
    calls = re.findall(r"\brosidl_generate_interfaces\s*\(([^)]*)\)", cmake, re.I)
    listed = set()
    for call in calls:
        for token in call.split()[1:]:
            value = token.strip('"')
            if "$" in value:
                raise CheckError(f"{name} 含动态接口列表，需结合构建核实")
            if value.endswith((".msg", ".srv", ".action", ".idl")):
                listed.add(value)
    actual = set()
    for kind, separators in (("msg", 0), ("srv", 1), ("action", 2), ("idl", None)):
        subdir = folder / kind
        if subdir.is_symlink():
            raise CheckError(f"{name} 接口目录为链接")
        if not subdir.is_dir():
            continue
        for path in walk(subdir):
            if path.suffix != "." + kind:
                continue
            actual.add(path.relative_to(folder).as_posix())
            comment = re.compile(r"""("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|#.*""")
            lines = [
                (line if separators is None else comment.sub(r"\1", line)).strip()
                for line in path.read_text().splitlines()
            ]
            snapshot[f"{package}/{path.relative_to(folder).as_posix()}"] = [
                line for line in lines if line
            ]
            if separators is not None:
                issues.extend(field_issues(path.relative_to(root).as_posix(), lines))
            if separators is not None and lines.count("---") != separators:
                issues.append(
                    finding(
                        path.relative_to(root).as_posix(),
                        1,
                        "ROS-SECTIONS",
                        f"{kind} 应有 {separators} 个分隔符",
                    )
                )
    for item in sorted(actual - listed):
        issues.append(finding(name, 1, "ROS-UNLISTED", f"接口未显式登记 {item}"))
    for item in sorted(listed - actual):
        issues.append(finding(name, 1, "ROS-MISSING", f"未找到登记接口 {item}"))
    return sorted(actual)


def ros_packages(root, files, options, output):
    """解析 ROS 包、核查静态构建声明并检测包间直接构建依赖环。

    Args:
        root: 工程根目录。
        files: 本次源码语言映射，包清单独立指定。
        options: paths 指定包清单或工作空间源目录。
        output: 证据目录。
    """
    snapshot = {}
    manifests = set()
    for name in options.get("paths", ["src"]):
        path = inside(root, name)
        if not path.exists() or (root / name).is_symlink():
            raise CheckError(f"包路径无效 {name}")
        found = {
            item
            for item in ([path] if path.is_file() else walk(path))
            if item.name == "package.xml"
        }
        if not found:
            raise CheckError(f"未找到 package.xml {name}")
        manifests.update(found)
    if not manifests:
        raise CheckError("包清单为空")
    packages, issues, graph = {}, [], {}
    for path in sorted(manifests):
        rel = path.relative_to(root).as_posix()
        doc = ElementTree.parse(path).getroot()
        name = doc.findtext("name", "").strip()
        if doc.tag != "package" or not name or name in packages:
            issues.append(finding(rel, 1, "ROS-NAME", "包名重复或清单结构错误"))
            continue
        deps = sorted(
            {
                (node.text or "").strip()
                for node in doc
                if node.tag in {"depend", "build_depend", "buildtool_depend"}
                and "condition" not in node.attrib
            }
        )
        graph[name] = deps
        kind = doc.findtext("export/build_type", "").strip()
        packages[name] = dict(
            manifest=rel,
            build_type=kind,
            build_dependencies=deps,
            version=doc.findtext("version"),
            licenses=[entry.text for entry in doc.findall("license")],
        )
        if kind == "ament_cmake" or "ament_cmake" in deps:
            build = path.parent / "CMakeLists.txt"
            if not build.is_file() or build.is_symlink():
                issues.append(
                    finding(rel, 1, "ROS-CMAKE", "缺少可核对的 CMakeLists.txt")
                )
                continue
            text = re.sub(r"#[^\n]*", "", build.read_text())
            match = re.search(r'\bproject\s*\(\s*"?([\w-]+)', text, re.I)
            if not match or match[1] != name:
                issues.append(
                    finding(
                        rel,
                        1,
                        "ROS-PROJECT",
                        "CMake project 与包名不一致或无法静态解析",
                    )
                )
            packages[name]["interfaces"] = interfaces(
                root, path.parent, text, issues, snapshot, name
            )
    if "interface_baseline" in options:
        issues.extend(compare_interfaces(root, options["interface_baseline"], snapshot))
    artifact = save(output, "interface-snapshot", snapshot)
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        issues.append(
            finding("", 1, "ROS-CYCLE", "构建依赖环 " + " → ".join(exc.args[1]))
        )
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        evidence=save(output, "packages", packages),
        interface_snapshot=artifact,
        scope="静态包名、无条件构建依赖和 ament_cmake 字面量接口登记；不展开宏或验证运行时通信",
    )


def scalar_type(name):
    """映射可以确定的 C++ 标量类型。

    Args:
        name: 类型拼写。
    """
    if re.fullmatch(
        r"(?:signed |unsigned )?(?:short|int|long|long long)|(?:std::)?u?int(?:8|16|32|64)_t",
        name,
    ):
        return int
    return {"bool": bool, "float": float, "double": float, "std::string": str}.get(name)


def local_type(call, name):
    """仅追踪同一语句块内在调用前声明的简单变量。

    Args:
        call: 声明参数的调用节点。
        name: 默认值标识符。
    """
    if not re.fullmatch(r"\w+", name):
        return None
    statement = call
    while statement.parent and statement.parent.type != "compound_statement":
        if statement.parent.type in {
            "lambda_expression",
            "if_statement",
            "for_statement",
            "while_statement",
            "for_range_loop",
        }:
            return None
        statement = statement.parent
    if not statement.parent:
        return None
    previous = statement.prev_named_sibling
    while previous:
        if previous.type == "declaration":
            for item in previous.children_by_field_name("declarator"):
                if item.type == "init_declarator":
                    item = item.child_by_field_name("declarator")
                if item.text.decode() == name:
                    kind = previous.child_by_field_name("type")
                    return scalar_type(kind.text.decode()) if kind else None
        previous = previous.prev_named_sibling
    return None


def declarations(path, function, uses):
    """读取 Python 和 C++ 语法树里的参数调用，动态参数交由人工确认。

    Args:
        path: 单个节点源码路径。
        function: 声明参数的函数名或包装函数名。
        uses: 按参数名收集读取位置。
    """
    import ast

    text = path.read_text()
    if path.suffix == ".py":
        from .ros_graph import argument, symbol

        tree = ast.parse(text)
        parents = {
            child: node
            for node in ast.walk(tree)
            for child in ast.iter_child_nodes(node)
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            target = symbol(node.func)
            if target not in {function, "get_parameter", "get_parameter_or"}:
                continue
            key = argument(node, 0, "name")
            key = key.value if isinstance(key, ast.Constant) else None
            parent = parents[node]
            while isinstance(parent, ast.Attribute):
                parent = parents[parent]
            if isinstance(key, str) and not isinstance(parent, ast.Expr):
                uses.setdefault(key, []).append(node.lineno)
            if target == function:
                default = argument(node, 1, "value")
                yield node.lineno, key, (
                    default.value if isinstance(default, ast.Constant) else None
                )
        return
    from tree_sitter import Parser, Language
    import tree_sitter_cpp
    from .cpp import nodes

    tree = Parser(Language(tree_sitter_cpp.language())).parse(text.encode())
    if tree.root_node.has_error:
        raise CheckError("C++ 参数声明语法树不完整")
    for call in nodes(tree.root_node):
        if call.type != "call_expression":
            continue
        target = call.child_by_field_name("function").text.decode()
        method = re.search(r"(?:^|\.|->|::)(\w+)(?:<.*>)?$", target)
        if not method or method[1] not in {
            function,
            "get_parameter",
            "get_parameter_or",
        }:
            continue
        args = [
            arg.text.decode()
            for arg in call.child_by_field_name("arguments").named_children
            if arg.type != "comment"
        ]
        name, default = (args + ["", ""])[:2]
        key = name[1:-1] if re.fullmatch(r'"[\w.]+"', name) else None
        if key and (
            call.parent.type != "expression_statement"
            or (method[1] != function and len(args) >= 2)
        ):
            uses.setdefault(key, []).append(call.start_point.row + 1)
        if method[1] != function:
            continue
        wrapped = re.fullmatch(r'std::string\(\s*("[^"\\]*")\s*\)', default)
        if wrapped:
            default = wrapped[1]
        if default in {"true", "false"}:
            value = default == "true"
        elif re.fullmatch(r'-?\d+(?:\.\d+)?|"[^"\\]*"', default):
            value = ast.literal_eval(default)
        else:
            value = None
        # 仅知道类型时传递类型对象，避免虚构默认值和覆盖记录。
        if "<" in target:
            # 嵌套模板和未知别名不能回退到实参的标量类型。
            template = re.fullmatch(r"[^<>]+<\s*([^<>]+?)\s*>", target)
            expected = scalar_type(template[1]) if template else None
            if type(value) is not expected:
                value = expected
        elif value is None:
            value = local_type(call, default)
        yield call.start_point.row + 1, key, value


def parameter_map(mapping):
    """将嵌套参数转成点分名称，拒绝重复路径和循环引用。

    Args:
        mapping: 单节点的 ros__parameters 映射。
    """
    result = {}
    seen = set()
    stack = [("", mapping)]
    while stack:
        prefix, group = stack.pop()
        if id(group) in seen:
            raise CheckError("参数组包含重复映射引用")
        if not isinstance(group, dict) or not group:
            raise CheckError("参数组为空或无效")
        seen.add(id(group))
        for key, value in group.items():
            if not isinstance(key, str) or any(
                not part.strip() for part in key.split(".")
            ):
                raise CheckError("参数键需要非空名称")
            name = prefix + key
            if isinstance(value, dict):
                stack.append((name + ".", value))
            elif name in result:
                raise CheckError(f"参数路径展开后重复 {name}")
            else:
                result[name] = value
    return result


def ros_parameters(root, files, options, output):
    """比对单节点 ROS 参数文件和字面量声明，动态声明不得静默通过。

    Args:
        root: 工程根目录。
        files: 选定的源码映射。
        options: 节点名、配置、源码及声明函数名。
        output: 证据目录。
    """
    import yaml

    source, config, node = options["source"], options["config"], options["node"]
    if files.get(source) not in {"cpp", "python"}:
        raise CheckError("节点源码不在已选范围")

    class UniqueLoader(yaml.SafeLoader):
        """拒绝 YAML 中后值覆盖前值。"""

        def construct_mapping(self, node, deep=False):
            """检查当前映射的键数。

            Args:
                node: 当前映射节点。
                deep: 是否递归构造子值。
            """
            result = super().construct_mapping(node, deep)
            if len(result) != len(node.value):
                raise CheckError("参数 YAML 包含重复键")
            return result

    data = yaml.load(inside(root, config).read_text(), Loader=UniqueLoader)
    params = parameter_map(data[node]["ros__parameters"])
    declared, issues, manual = {}, [], []
    missing = sorted(set(options.get("required_parameters", [])) - params.keys())
    for key in missing:
        issues.append(
            finding(config, 1, "ROS-MISSING-PARAMETER", f"参数文件未显式设置 {key}")
        )
    uses, overrides, inferred = {}, [], {}
    dynamic = False
    for line, name, default in declarations(
        inside(root, source), options.get("function", "declare_parameter"), uses
    ):
        if not isinstance(name, str) or not name:
            dynamic = True
            manual.append(dict(file=source, line=line, reason="动态参数名需人工确认"))
            continue
        if name in declared:
            issues.append(
                finding(source, line, "ROS-DUPLICATE", f"重复参数声明 {name}")
            )
        declared[name] = line
        if isinstance(default, type):
            inferred[name] = default.__name__
        if name in params:
            if default is None:
                manual.append(
                    dict(file=source, line=line, reason=f"{name} 类型需人工确认")
                )
            elif type(params[name]) is not (
                default if isinstance(default, type) else type(default)
            ):
                issues.append(
                    finding(source, line, "ROS-TYPE", f"{name} 配置与默认值类型不同")
                )
            elif name not in inferred and params[name] != default:
                overrides.append(name)
    unused = sorted(declared.keys() - uses.keys())
    for key in unused:
        if options.get("require_usage", False):
            issues.append(
                finding(
                    source,
                    declared[key],
                    "ROS-UNUSED",
                    f"参数 {key} 未见使用声明返回值或读取结果，请核对实际读取路径",
                )
            )
        else:
            manual.append(
                dict(
                    file=source,
                    line=declared[key],
                    reason=f"参数 {key} 未见直接使用，需人工确认",
                )
            )
    if not declared:
        raise CheckError("未找到可静态核实的参数声明")
    unknown = sorted(params.keys() - declared.keys())
    if not dynamic:
        for key in unknown:
            issues.append(finding(config, 1, "ROS-UNKNOWN", f"没有找到参数声明 {key}"))
    evidence = save(
        output,
        "parameters",
        dict(
            declarations=declared,
            missing_required=missing,
            usage_lines=uses,
            without_usage=unused,
            overridden_defaults=sorted(overrides),
            inferred_types=inferred,
            unmatched=unknown,
            defaults_only=sorted(declared.keys() - params.keys()),
        ),
    )
    return dict(
        status="error" if dynamic else "fail" if issues else "pass",
        findings=issues,
        exceptions=manual,
        evidence=evidence,
        reason="存在动态参数名，无法核实全部配置" if dynamic else "",
        scope=f"单节点参数配置（含嵌套映射），{len(declared)-len(unused)}/{len(declared)} 项声明有返回值使用或读取证据，{len(overrides)} 个同类型默认值被覆盖，不证明运行时生效",
    )
