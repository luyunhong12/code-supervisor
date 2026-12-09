"""异常管理的配置、CLI 集成和指纹验证。"""

from datetime import date
import hashlib
import json
from pathlib import Path

import pytest

from code_supervisor import cli, config, exceptions
from code_supervisor.tasks import CheckError


def report_time(path):
    """读取报告生成时间，用于选择最新一次 CLI 结果。

    Args:
        path: 需要读取的报告路径。
    """
    return path.stat().st_mtime_ns


@pytest.mark.parametrize("value", ["", 1])
def test_exception_config_boundary(tmp_path, value):
    """例外配置必须指向存在的工程内文件。

    Args:
        tmp_path: 独立工程目录。
        value: 需要核对的边界值。
    """
    path = tmp_path / "supervisor.toml"
    path.write_text("version=1\nexceptions=" + json.dumps(value) + "\n")
    with pytest.raises(ValueError):
        config.load(tmp_path, path)


def test_missing_exception_file(tmp_path):
    """缺失例外文件不能作为空例外列表使用。

    Args:
        tmp_path: 独立工程目录。
    """
    path = tmp_path / "supervisor.toml"
    path.write_text('version=1\nexceptions="missing.json"\n')
    with pytest.raises(ValueError, match="不存在"):
        config.load(tmp_path, path)


def test_real_exception_cli(tmp_path, monkeypatch, capsys):
    """从真实报告登记例外，重新执行后只改变门禁，不删除诊断。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
        capsys: 捕获终端输出。
    """
    (tmp_path / "a.py").write_text(
        '"""测试模块。"""\ndef missing(value):\n    return value\n'
    )
    cfg = tmp_path / "supervisor.toml"
    cfg.write_text('version=1\nchecks=["python-docs"]\n')
    monkeypatch.setattr("sys.argv", ["supervisor", "check", str(tmp_path)])
    assert cli.main() == 1
    report = max(
        (tmp_path / ".generated/supervisor").glob("*/report.json"), key=report_time
    )
    issue = json.loads(report.read_text())["results"][0]["findings"][0]
    entry = dict(
        id="EX-1",
        check="python-docs",
        fingerprint=issue["fingerprint"],
        owner="团队",
        reason="契约迁移",
        expires="2099-01-01",
    )
    (tmp_path / "exceptions.json").write_text(
        json.dumps(dict(version=1, exceptions=[entry]))
    )
    cfg.write_text(cfg.read_text() + 'exceptions="exceptions.json"\n')
    assert cli.main() == 0
    report = max(
        (tmp_path / ".generated/supervisor").glob("*/report.json"), key=report_time
    )
    data = json.loads(report.read_text())
    assert (
        data["results"][0]["status"] == "fail"
        and data["results"][0]["gate_status"] == "pass"
    )
    assert "exceptions.json" in data["policy_hashes"]
    assert "例外已精确匹配" in (report.parent / "report.txt").read_text()


def test_fingerprint_unicode_compatibility():
    """既有 UTF-8 规范指纹不能随 JSON 显示模式改变。"""
    issue = dict(file="组件.js", line=2, rule="DOC", message="缺少说明")
    expected = hashlib.sha256(
        '["frontend-docs", "组件.js", 2, "DOC", "缺少说明"]'.encode()
    ).hexdigest()
    assert exceptions.fingerprint("frontend-docs", issue) == expected


def exception_entry():
    """构造一条完整的精确诊断例外。"""
    issue = dict(file="a", line=1, rule="DOC", message="说明")
    entry = dict(
        id="EX",
        check="python-docs",
        fingerprint=exceptions.fingerprint("python-docs", issue),
        owner="团队",
        reason="迁移",
        expires="2027-01-01",
    )
    return issue, entry


@pytest.mark.parametrize(
    "kind", ["type", "blank", "duplicate-id", "duplicate-fingerprint", "expiry"]
)
def test_exception_independent_constraints(tmp_path, kind):
    """身份、字段和时钟约束分别生效，并说明具体失效原因。

    Args:
        tmp_path: 独立工程目录。
        kind: 协议数据的边界变体。
    """
    issue, entry = exception_entry()
    items = [entry]
    if kind == "type":
        entry["owner"] = 1
    if kind == "blank":
        entry["owner"] = " "
    if kind == "duplicate-id":
        items.append(dict(entry, fingerprint="other"))
    if kind == "duplicate-fingerprint":
        items.append(dict(entry, id="other"))
    p = tmp_path / "exceptions.json"
    p.write_text(json.dumps(dict(version=1, exceptions=items)))
    rows = [dict(id="python-docs", status="fail", findings=[issue])]
    if kind == "expiry":
        exceptions.apply_exceptions(rows, p, date(2027, 1, 2))
        assert "到期" in rows[-1]["reason"] and cli.outcome(rows) == 1
    else:
        with pytest.raises(ValueError):
            exceptions.apply_exceptions(rows, p, date(2026, 1, 1))
