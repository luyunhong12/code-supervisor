"""例外不得隐藏执行错误，过期或失效记录必须维护。"""

from copy import deepcopy
from datetime import date
import json

import pytest

from code_supervisor.exceptions import apply_exceptions, fingerprint
from code_supervisor.cli import outcome


def fixture_data(tmp_path):
    """构造精确例外和原始失败结果。

    Args:
        tmp_path: 临时工程路径。
    """
    issue = dict(file="a.js", line=1, rule="DOC", message="缺少说明")
    rows = [dict(id="frontend-docs", status="fail", findings=[issue])]
    entry = dict(
        id="EX-1",
        check="frontend-docs",
        fingerprint=fingerprint("frontend-docs", issue),
        owner="team",
        reason="等待公共 API 迁移",
        expires="2027-01-01",
    )
    path = tmp_path / "exceptions.json"
    path.write_text(json.dumps(dict(version=1, exceptions=[entry])))
    return rows, path, entry


def test_accept_preserves_evidence(tmp_path):
    """接受例外不删除原始失败，不影响报告差异的原始诊断。

    Args:
        tmp_path: 临时工程路径。
    """
    rows, path, _ = fixture_data(tmp_path)
    apply_exceptions(rows, path, date(2026, 12, 4))
    assert rows[0]["status"] == "fail"
    assert rows[0]["findings"][0]["exception"]["owner"] == "team"
    assert outcome(rows) == 0


@pytest.mark.parametrize(
    "change", ["expired", "moved", "error", "duplicate", "forbidden"]
)
def test_invalid_exception_never_passes(tmp_path, change):
    """验证过期、位置变化、错误和禁止类别都不能被豁免。

    Args:
        tmp_path: 临时工程路径。
        change: 无效例外种类。
    """
    rows, path, entry = fixture_data(tmp_path)
    if change == "expired":
        entry["expires"] = "2020-01-01"
    if change == "moved":
        rows[0]["findings"][0]["line"] = 2
    if change == "error":
        rows[0]["status"] = "error"
    if change == "forbidden":
        entry["check"] = "js-coverage"
    entries = [entry, deepcopy(entry)] if change == "duplicate" else [entry]
    path.write_text(json.dumps(dict(version=1, exceptions=entries)))
    if change in {"duplicate", "forbidden"}:
        with pytest.raises(ValueError):
            apply_exceptions(rows, path, date(2026, 12, 4))
    else:
        apply_exceptions(rows, path, date(2026, 12, 4))
        assert outcome(rows) != 0


@pytest.mark.parametrize(
    "change",
    [
        "unused",
        "not-run",
        "not-applicable",
        "unselected",
        "partial",
        "unparsed",
        "parse",
        "duplicate-diagnostic",
    ],
)
def test_exception_cannot_hide_incomplete_results(tmp_path, change):
    """不完整结果、额外诊断和解析失败仍阻断门禁。

    Args:
        tmp_path: 例外目录。
        change: 构造的不可豁免场景。
    """
    rows, path, entry = fixture_data(tmp_path)
    if change == "unused":
        rows[0]["findings"] = []
    elif change in {"not-run", "not-applicable"}:
        rows[0]["status"] = change
    elif change == "unselected":
        rows[0]["selected"] = False
    elif change == "partial":
        rows[0]["findings"].append(
            dict(file="b.js", line=1, rule="DOC", message="缺少说明")
        )
    elif change == "unparsed":
        rows[0]["unparsed_files"] = ["b.js"]
    elif change == "parse":
        rows[0]["findings"][0]["rule"] = "JS-PARSE"
        entry["fingerprint"] = fingerprint("frontend-docs", rows[0]["findings"][0])
        path.write_text(json.dumps(dict(version=1, exceptions=[entry])))
    else:
        rows[0]["findings"] *= 2
    apply_exceptions(rows, path, date(2026, 12, 4))
    assert outcome(rows) != 0


@pytest.mark.parametrize(
    "data",
    [
        [],
        {},
        {"version": True, "exceptions": []},
        {"version": 2, "exceptions": []},
        {"version": 1, "exceptions": {}},
        {"version": 1, "exceptions": [{}]},
        {"version": 1, "exceptions": [], "extra": 0},
    ],
)
def test_exception_schema_rejects_ambiguous_input(tmp_path, data):
    """配置边界拒绝错误版本、类型或不完整记录。

    Args:
        tmp_path: 例外目录。
        data: 无效配置。
    """
    rows, path, _ = fixture_data(tmp_path)
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        apply_exceptions(rows, path, date(2026, 12, 4))


def test_exception_expiry_is_inclusive_and_sarif_retains_issue(tmp_path):
    """到期日当天有效，SARIF 标注接受且保留诊断。

    Args:
        tmp_path: 例外目录。
    """
    from code_supervisor.reporting import sarif

    rows, path, _ = fixture_data(tmp_path)
    apply_exceptions(rows, path, date(2027, 1, 1))
    assert outcome(rows) == 0
    report = sarif(dict(root=str(tmp_path), results=rows, version="0.3.0", exit_code=0))
    issue = report["runs"][0]["results"][0]
    assert issue["suppressions"][0]["status"] == "accepted"
    assert issue["message"]["text"] == "缺少说明"


def test_no_exception_file_still_fingerprints(tmp_path):
    """未配置例外时不改变失败，仍提供后续审核所需标识。

    Args:
        tmp_path: 临时目录。
    """
    rows, _, _ = fixture_data(tmp_path)
    apply_exceptions(rows, None)
    assert outcome(rows) == 1
    assert len(rows[0]["findings"][0]["fingerprint"]) == 64
