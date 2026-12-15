"""按编译数据库对选定翻译单元做预处理，保留原文件与行号。"""

from collections import defaultdict
import hashlib
import json
import re
import shlex

from .config import inside
from .tasks import CheckError, run, tool


def flags(root, directory, path, entry):
    """仅读取可重现的预处理选项，不运行数据库中记载的命令。

    Args:
        root: 工程根目录。
        directory: 编译条目的工作目录。
        path: 该条目对应的翻译单元。
        entry: 编译数据库中的一项。
    """
    args = entry.get("arguments")
    if args is None and isinstance(entry.get("command"), str):
        args = shlex.split(entry["command"])
    if (
        not isinstance(args, list)
        or len(args) < 2
        or not all(isinstance(x, str) and x for x in args)
    ):
        raise CheckError("编译条目缺少有效参数")
    language = "c" if path.suffix == ".c" else "c++"
    options = []
    tokens = iter(args[1:])
    found = False
    for token in tokens:
        if token in {"-c", "-MD", "-MMD", "-MP", "-g", "-pipe", "-w"} or (
            token.startswith("-W") and "," not in token
        ):
            continue
        if token in {"-o", "-MF", "-MT", "-MQ"}:
            if next(tokens, None) is None:
                raise CheckError("编译输出选项不完整")
            continue
        if token == "-x":
            language = next(tokens, "")
            if language not in {"c", "c++"}:
                raise CheckError("仅支持 C 或 C++ 翻译单元")
            continue
        if token in {"-I", "-isystem", "-iquote", "-include", "-D", "-U"}:
            value = next(tokens, "")
            if not value or value.startswith(("-", "@")):
                raise CheckError("预处理选项缺少参数")
            if token in {"-D", "-U"}:
                options.append(token + value)
            else:
                if token != "-include" or "/" in value:
                    value = str(inside(root, directory / value))
                options.extend([token, value])
            continue
        if token.startswith("-I") and len(token) > 2:
            options.append("-I" + str(inside(root, directory / token[2:])))
        elif token.startswith(("-D", "-U")) or re.fullmatch(
            r"-std=[\w+.-]+|-O[0-3sgz]|-f(?:PIC|pic|PIE|pie)|-pthread|-DNDEBUG", token
        ):
            options.append(token)
        elif not token.startswith(("-", "@")) and (directory / token).resolve() == path:
            found = True
        else:
            raise CheckError(f"无法可靠重现编译选项 {token}，请提供受支持的编译条目")
    if not found:
        raise CheckError("命令中的源文件与编译数据库不一致")
    return language, options


def fragments(data, root, directory, selected):
    """根据预处理器行标记拆分项目内源码，禁止混入系统头文件。

    Args:
        data: 预处理输出字节。
        root: 项目目录。
        directory: 预处理工作目录。
        selected: 选定的文件集合。
    """
    parts = defaultdict(dict)
    current = None
    line = 0
    for raw in data.split(b"\n"):
        match = re.fullmatch(rb'# (\d+) "([^"]+)"(?: [0-9 ]+)?', raw)
        if match:
            current = None
            line = int(match[1])
            value = match[2].decode()
            if not value.startswith("<"):
                path = (directory / value).resolve()
                if path.is_relative_to(root):
                    name = path.relative_to(root).as_posix()
                    if name in selected:
                        current = name
            continue
        if current and raw.strip():
            if line <= 0 or line > 1000000:
                raise CheckError(f"{current} 无法唯一映射预处理行号")
            parts[current][line] = parts[current].get(line, b"") + b" " + raw
        line += 1
    for path, lines in parts.items():
        yield path, b"\n".join(lines.get(n, b"") for n in range(1, max(lines) + 1))


def preprocess(root, paths, options, output):
    """解析选定翻译单元，仅使用固定 GNU 预处理器，冲突变体不能静默覆盖。

    Args:
        root: 工程根目录。
        paths: C 与 C++ 范围。
        options: 编译数据库路径和超时。
        output: 独立报告目录。
    """
    name = options.get("compile_database")
    if not name:
        return {}, {}
    database = inside(root, name)
    data = database.read_bytes()
    entries = json.loads(data)
    if not isinstance(entries, list) or not entries:
        raise CheckError("编译数据库必须是非空数组")
    selected = set(paths)
    units = []
    expanded = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or not all(
            isinstance(entry.get(key), str) and entry[key]
            for key in ("file", "directory")
        ):
            raise CheckError("编译条目需要 file 和 directory")
        directory = inside(root, database.parent / entry["directory"])
        path = inside(root, directory / entry["file"])
        relative = path.relative_to(root).as_posix()
        if relative not in selected:
            continue
        language, arguments = flags(root, directory, path, entry)
        dest = output / f"unit-{index}.i"
        run(
            [tool("cpp"), "-E", "-x", language, *arguments, str(path), "-o", str(dest)],
            directory,
            output,
            f"preprocess-{index}",
            options.get("timeout", 60),
        )
        members = []
        for source, body in fragments(dest.read_bytes(), root, directory, selected):
            if source in expanded and expanded[source][1] != body:
                raise CheckError(f"{source} 存在不同预处理变体，请按构建目标分别核对")
            expanded[source] = (language, body)
            members.append(source)
        if relative not in members:
            raise CheckError(f"{relative} 未获得可映射的预处理源码")
        units.append(
            dict(file=relative, language=language, members=sorted(members), index=index)
        )
    if not units:
        raise CheckError("编译数据库未匹配选定的翻译单元")
    if database.read_bytes() != data:
        raise CheckError("预处理期间编译数据库发生变化")
    return expanded, dict(
        database=name,
        sha256=hashlib.sha256(data).hexdigest(),
        units=units,
        raw_files=sorted(selected - expanded.keys()),
    )
