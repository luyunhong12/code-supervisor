"""按原生 TOML 与 INI 语法关联紧邻注释，保留逐参数路径和诊断行号。"""

import configparser
import re
import tomllib


def pointer(path, key):
    """连接经过 JSON Pointer 转义的参数路径。

    Args:
        path: 父节点路径。
        key: 当前声明名称或数组下标。
    """
    return path + "/" + str(key).replace("~", "~0").replace("/", "~1")


def toml_parameters(source):
    """检查 TOML 1.0 声明，内联表子字段允许使用外部逐路径说明。

    Args:
        source: 完整 TOML 文本；重复键和不完整语法由原生解析器拒绝。
    """
    from tomlkit import parse
    from tomlkit.items import AoT, Array, Comment, InlineTable, Table, Whitespace

    tomllib.loads(source)
    document = parse(source)
    rows, pending = [], []
    line = 1

    def emit(path, description, position):
        """记录独立声明，不将容器说明继承给成员。

        Args:
            path: 已转义的绝对参数路径。
            description: 当前声明自己的说明。
            position: 原始声明行号。
        """
        rows.append(
            dict(
                line=position, parameter=path, description=description, owner="TOML配置"
            )
        )

    def inline(value, path, position):
        """枚举内联表和数组内的实际字段。

        Args:
            value: 保留语法的 TOML 值。
            path: 当前值的参数路径。
            position: 包含该值的声明行号。
        """
        if isinstance(value, InlineTable):
            for key, child in value.items():
                name = pointer(path, key)
                emit(name, "", position)
                inline(child, name, position)
        elif isinstance(value, Array):
            for index, child in enumerate(value):
                inline(child, pointer(path, index), position)

    def table(value, path):
        """消费显式表头，隐式父表不创建虚假参数。

        Args:
            value: 当前表的语法节点。
            path: 当前表的参数路径。
        """
        nonlocal line
        if not value.is_super_table():
            line += value.trivia.indent.count("\n")
            emit(path, "\n".join(pending + [value.trivia.comment.lstrip("# ")]), line)
            pending.clear()
            line += value.trivia.trail.count("\n")
        visit(value.value, path)

    def visit(container, path):
        """依次遍历有序声明并累计实际源代码行数。

        Args:
            container: 保留空白与注释的 TOML 容器。
            path: 当前容器路径。
        """
        nonlocal line
        for key, value in container.body:
            if isinstance(value, Comment):
                pending.append(value.trivia.comment.lstrip("# "))
                line += value.as_string().count("\n")
            elif isinstance(value, Whitespace):
                if "\n" in value.as_string():
                    pending.clear()
                line += value.as_string().count("\n")
            else:
                name = pointer(path, key.key)
                if isinstance(value, Table):
                    table(value, name)
                elif isinstance(value, AoT):
                    for index, item in enumerate(value):
                        table(item, pointer(name, index))
                else:
                    line += value.trivia.indent.count("\n")
                    emit(
                        name,
                        "\n".join(pending + [value.trivia.comment.lstrip("# ")]),
                        line,
                    )
                    pending.clear()
                    inline(value, name, line)
                    line += value.as_string().count("\n") + value.trivia.trail.count(
                        "\n"
                    )

    visit(document, "")
    return rows


def ini_parameters(source):
    """按严格 ConfigParser 方言检查 INI；默认值只在声明处计数。

    Args:
        source: INI 文本，键名不区分大小写；插值保持原文不执行。
    """
    parser = configparser.ConfigParser(
        interpolation=None,
        strict=True,
        inline_comment_prefixes=("#", ";"),
        empty_lines_in_values=False,
    )
    parser.read_string(source)
    rows, pending = [], []
    section, indent = "", None
    for number, raw in enumerate(source.splitlines(), 1):
        text = raw.strip()
        if not text:
            pending.clear()
            indent = None
            continue
        if text.startswith(("#", ";")):
            pending.append(text[1:].strip())
            continue
        leading = len(raw) - len(raw.lstrip())
        if indent is not None and leading > indent:
            pending.clear()
            continue
        comment = re.search(r"(?<!\S)[#;]", raw)
        description = "\n".join(
            pending + ([raw[comment.start() + 1 :].strip()] if comment else [])
        )
        pending.clear()
        code = raw[: comment.start()].strip() if comment else text
        header = re.fullmatch(r"\[([^\]]+)\]", code)
        if header:
            section = pointer("", header[1])
            name = section
            indent = None
        else:
            option = re.fullmatch(r"([^:=]+?)\s*[:=].*", code)
            if option is None:
                raise ValueError(f"INI 第 {number} 行无法可靠关联注释")
            name = pointer(section, parser.optionxform(option[1].strip()))
            indent = leading
        rows.append(
            dict(line=number, parameter=name, description=description, owner="INI配置")
        )
    return rows
