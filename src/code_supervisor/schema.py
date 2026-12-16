"""在内存库重放受限的建表迁移，对照 Java DTO 与接口样本。"""

from contextlib import closing
import re
import sqlite3

from .checks import finding
from .config import inside
from .runtime_contracts import read_json
from .tasks import CheckError, save
from .telemetry import compatible, dto_fields


def schema_columns(root, scripts, table):
    """仅接纳建表、建索引和修改表的单条 DDL，禁止读写外部数据库。

    Args:
        root: 项目根目录。
        scripts: 按实际迁移顺序给出的文件列表。
        table: 目标表名。
    """
    seen = set()
    with closing(sqlite3.connect(":memory:")) as db:
        for name in scripts:
            path = inside(root, name)
            if path in seen or path.suffix.lower() != ".sql":
                raise CheckError(f"迁移文件重复或扩展名无效 {name}")
            seen.add(path)
            sql = path.read_text(encoding="utf-8-sig")
            if len(sql) > 1000000:
                raise CheckError("单份迁移文件超过一百万字符")
            start = count = 0
            for match in re.finditer(";", sql + "\n;"):
                end = match.end()
                statement = sql[start:end]
                if end <= len(sql) and not sqlite3.complete_statement(statement):
                    continue
                start = end
                statement = re.sub(
                    r"\A(?:\s|--[^\n]*(?:\n|$)|/\*.*?\*/)*", "", statement, flags=re.S
                )
                if not statement.strip(" ;\n\t\r"):
                    continue
                if not re.match(
                    r"(?:CREATE\s+(?:TABLE|(?:UNIQUE\s+)?INDEX)|ALTER\s+TABLE)\s+",
                    statement,
                    re.I,
                ) or re.search(r"\bSELECT\b", statement, re.I):
                    raise CheckError(f"{name} 含不支持的迁移语句")
                db.execute(statement)
                count += 1
            if not count:
                raise CheckError(f"{name} 无可验证迁移")
        columns = {
            row[1]: row[2].upper()
            for row in db.execute("SELECT * FROM pragma_table_info(?)", (table,))
        }
        if not columns:
            raise CheckError(f"迁移后没有找到表 {table}")
        return columns


def matches(kind, column):
    """核对受支持的 Java 标量与 SQL 声明类型族。

    Args:
        kind: Java 字段类型。
        column: SQL 列声明。
    """
    sql = column.split("(")[0].strip()
    if kind == "String":
        return sql in {"TEXT", "VARCHAR", "CHAR", "NVARCHAR"}
    if kind in {"long", "Long", "Integer", "int"}:
        return sql in {"INTEGER", "INT", "BIGINT", "SMALLINT"}
    if kind in {"boolean", "Boolean"}:
        return sql in {"BOOLEAN", "BOOL", "INTEGER"}
    return kind in {"float", "Float", "double", "Double"} and sql in {
        "REAL",
        "DOUBLE",
        "FLOAT",
    }


def schema(root, files, options, output):
    """以 DTO 为基准核对列名、类型族和可选的 JSON 样本。

    Args:
        root: 项目根目录。
        files: 已选语言源码。
        options: 有序迁移、目标表、DTO、列映射与响应样本。
        output: 本轮独立证据目录。
    """
    dto = options["dto"]
    if (
        "files" in options
        or files.get(dto) != "java"
        or inside(root, dto) != root / dto
    ):
        raise CheckError("请通过 dto 指定扫描范围内的 Java 文件")
    columns = schema_columns(root, options["migrations"], options["table"])
    fields = dto_fields(root, dto, output, options)
    mapping = options.get("columns", {})
    targets = {key: mapping.get(key, key) for key in fields}
    if mapping.keys() - fields.keys() or len(set(targets.values())) != len(fields):
        raise CheckError("列映射包含未知字段或重复目标")
    issues = []
    for key, column in targets.items():
        if column not in columns or not matches(fields[key], columns[column]):
            issues.append(
                finding(
                    dto,
                    1,
                    "SQL-COLUMN",
                    f"{key} ({fields[key]}) 与列 {column} ({columns.get(column,'缺失')}) 不匹配",
                )
            )
    if "response" in options:
        if not options["response"].endswith(".json"):
            raise CheckError("响应样本必须是 .json 文件")
        sample = read_json(inside(root, options["response"]))
        if not isinstance(sample, dict):
            raise CheckError("响应样本须为扁平对象")
        wrong = set(sample) ^ set(fields)
        wrong.update(
            key
            for key in sample.keys() & fields.keys()
            if not compatible(fields[key], sample[key])
        )
        if wrong:
            issues.append(
                finding(
                    options["response"],
                    1,
                    "JSON-FIELDS",
                    f"响应与 DTO 字段或类型不符 {sorted(wrong)}",
                )
            )
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        report=save(
            output, "schema", dict(columns=columns, fields=fields, mapping=targets)
        ),
        scope=f"内存迁移 {len(options['migrations'])} 份，核对 {len(fields)} 个字段，不含实际数据库或在线响应。",
    )
