"""数据库、DTO 联合验证与短时并发验收。"""

import json

import pytest

from code_supervisor.adapters import advanced_checks, validate_settings
from code_supervisor.schema import schema_columns
from code_supervisor.tasks import CheckError


def exercise(root, name, settings, enabled=True):
    """使用正式适配器调度和工作目录。

    Args:
        root: 临时工程。
        name: 注册项名称。
        settings: 本例参数。
        enabled: 是否授权执行场景。
    """
    output = root / ".generated" / str(len(list((root / ".generated").glob("*"))))
    output.mkdir(parents=True)
    cfg = dict(checks=[name], settings={name: settings})
    validate_settings(cfg["settings"])
    (result,) = advanced_checks(
        root, cfg, {"Data.java": "java"}, output, "deep", enabled
    )
    return result


def test_schema_dto(tmp_path):
    """建表后改列，分别核对正常样本与错误的字段和类型。

    Args:
        tmp_path: 临时工程。
    """
    (tmp_path / "Data.java").write_text("class Data { long deviceId; String label; }")
    (tmp_path / "base.sql").write_text(
        "-- init\nCREATE TABLE device(id INTEGER PRIMARY KEY);CREATE INDEX ix ON device(id);"
    )
    (tmp_path / "alter.sql").write_text(
        "ALTER TABLE device ADD COLUMN label TEXT DEFAULT 'a;b';"
    )
    response = tmp_path / "data.json"
    response.write_text('{"deviceId":1,"label":"demo"}')
    settings = dict(
        migrations=["base.sql", "alter.sql"],
        table="device",
        dto="Data.java",
        columns={"deviceId": "id"},
        response="data.json",
    )
    assert exercise(tmp_path, "java-schema", settings, False)["status"] == "not-run"
    result = exercise(tmp_path, "java-schema", settings)
    assert result["status"] == "pass", result
    response.write_text('{"deviceId":"1","title":"demo"}')
    settings["columns"] = {"deviceId": "missing"}
    result = exercise(tmp_path, "java-schema", settings)
    assert result["status"] == "fail", result
    assert {issue["rule"] for issue in result["findings"]} == {
        "SQL-COLUMN",
        "JSON-FIELDS",
    }


def test_unsupported_ddl(tmp_path):
    """禁止执行无关 SQL 或将空迁移视作成功。

    Args:
        tmp_path: 临时目录。
    """
    for sql in (
        "",
        "-- empty",
        "CREATE TABLE t(x);ATTACH DATABASE 'bad' AS other;",
        "CREATE TABLE t AS SELECT 1;",
    ):
        (tmp_path / "test.sql").write_text(sql)
        with pytest.raises(CheckError):
            schema_columns(tmp_path, ["test.sql"], "t")


def test_concurrent(tmp_path):
    """校验并发分配、成功和失败样本、耗时阈值与缺少工具。

    Args:
        tmp_path: 临时测试工程。
    """
    entry = tmp_path / "job.py"
    entry.write_text("import sys\nprint(sys.argv[1])")
    settings = dict(
        inputs=["job.py"],
        argv=["{python}", "job.py", "{sample}"],
        workers=2,
        runs=4,
        p95_ms=10000,
    )
    assert exercise(tmp_path, "load-test", settings, False)["status"] == "not-run"
    result = exercise(tmp_path, "load-test", settings)
    assert result["status"] == "pass", result
    samples = json.loads(next(tmp_path.rglob("samples.json")).read_text())["samples"]
    assert sorted(row["sample"] for row in samples) == list(range(4))
    entry.write_text(
        "import sys,time\ntime.sleep(.02)\nsys.exit(int(sys.argv[1]=='1'))"
    )
    result = exercise(tmp_path, "load-test", dict(settings, p95_ms=1))
    assert {issue["rule"] for issue in result["findings"]} == {
        "LOAD-FAILED",
        "LOAD-P95",
    }
    assert (
        exercise(tmp_path, "load-test", dict(settings, argv=["missing-tool-123"]))[
            "status"
        ]
        == "error"
    )
    with pytest.raises(ValueError):
        exercise(tmp_path, "load-test", dict(settings, workers=9))


def test_npm_lock(tmp_path):
    """登记版本、摘要、配置漂移和空依赖表均有独立结果。

    Args:
        tmp_path: 临时 npm 工程。
    """
    from code_supervisor.npm_lock import verify

    package = dict(dependencies={"foo": "1.0.0"})
    (tmp_path / "package.json").write_text(json.dumps(package))
    row = dict(
        version="1.0.0",
        resolved="https://example.invalid/foo",
        integrity="sha256-" + "A" * 43 + "=",
    )
    lock = dict(lockfileVersion=3, packages={"": package, "node_modules/foo": row})
    path = tmp_path / "package-lock.json"
    path.write_text(json.dumps(lock))
    args = (tmp_path, {}, dict(paths=["."]), tmp_path)
    assert verify(*args)["status"] == "pass"
    row.update(version="2.0.0", integrity="sha512-broken")
    package["dependencies"]["foo"] = "3.0.0"
    path.write_text(json.dumps(lock))
    assert {f["rule"] for f in verify(*args)["findings"]} == {
        "NPM-DECLARATION",
        "NPM-VERSION",
        "NPM-INTEGRITY",
    }
    lock["packages"].pop("node_modules/foo")
    path.write_text(json.dumps(lock))
    with pytest.raises(CheckError):
        verify(*args)
