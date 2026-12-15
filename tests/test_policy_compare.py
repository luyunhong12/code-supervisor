"""规则变化不能冒充缺陷修复。"""

from copy import deepcopy

import pytest

from code_supervisor.reporting import compare_reports


def reports():
    """创建具有稳定规则身份的前后两份报告。"""
    before = dict(
        root="/p",
        files={"a.js": "javascript"},
        config_sha256="cfg",
        policy_hashes={"architecture.json": "strict"},
        rule_set_version="1",
        source_unchanged=True,
        results=[
            dict(
                id="js-dependencies",
                status="fail",
                findings=[
                    dict(file="a.js", line=1, rule="ARCH-BOUNDARY", message="越界")
                ],
            )
        ],
    )
    after = deepcopy(before)
    after["results"][0].update(status="pass", findings=[])
    return before, after


@pytest.mark.parametrize(
    "field,value",
    [
        ("policy_hashes", {"architecture.json": "relaxed"}),
        ("rule_set_version", "2"),
        ("toolchain", {"eslint": "new"}),
        ("exceptions_sha256", "new"),
    ],
)
def test_rule_change_is_unverified(field, value):
    """规范、规则集、工具或例外变化均不能判定旧问题修复。

    Args:
        field: 要修改的证据字段。
        value: 新证据值。
    """
    before, after = reports()
    after[field] = value
    result = compare_reports(before, after)
    assert result["scope_changed"] and result["policy_changed"]
    assert not result["resolved"] and len(result["unverified"]) == 1


def test_missing_policy_evidence():
    """旧报告缺少规范证据时保守处理。"""
    before, after = reports()
    before.pop("policy_hashes")
    after.pop("policy_hashes")
    result = compare_reports(before, after)
    assert result["policy_unknown"] and result["unverified"]


def test_unchanged_policy_allows_resolution():
    """相同规则与有效快照下仍可以确认修复。"""
    before, after = reports()
    assert compare_reports(before, after)["resolved"]


def test_architecture_change_without_policy_list():
    """即使项目未把规范列入 policy，也核对适配器记录的哈希。"""
    before, after = reports()
    before["results"][0]["architecture"] = {"policy_sha256": "old"}
    after["results"][0]["architecture"] = {"policy_sha256": "new"}
    assert compare_reports(before, after)["unverified"]


@pytest.mark.parametrize(
    "change,expected",
    [("same", 0), ("added", 1), ("policy", 2), ("snapshot", 2), ("error", 2)],
)
def test_incremental_gate_cli(tmp_path, monkeypatch, capsys, change, expected):
    """增量门禁不能把无效快照和规则变化作为成功基线。

    Args:
        tmp_path: 报告目录。
        monkeypatch: 替换 CLI 参数。
        capsys: 捕获比较输出。
        change: 报告变更场景。
        expected: 预期退出码。
    """
    import json
    import sys
    from code_supervisor.cli import main

    before, after = reports()
    after["exit_code"] = 0
    if change == "added":
        after["results"][0]["findings"] = [
            dict(file="new.js", line=1, rule="DOC", message="新增")
        ]
    if change == "policy":
        after["policy_hashes"] = {}
    if change == "snapshot":
        after["source_unchanged"] = False
    if change == "error":
        after["exit_code"] = 2
    paths = [tmp_path / "before.json", tmp_path / "after.json"]
    for path, report in zip(paths, [before, after]):
        path.write_text(json.dumps(report))
    monkeypatch.setattr(
        sys, "argv", ["supervisor", "compare", *map(str, paths), "--fail-on-new"]
    )
    assert main() == expected
    assert "resolved" in json.loads(capsys.readouterr().out)


def test_trends():
    """可比报告提供指标及去重的边变化，不将缺测指标补成零。"""
    old, new = reports()
    for report, coverage, branch, target in [
        (old, 78.5, None, "a"),
        (new, 80, 84, "b"),
    ]:
        report["profile"] = "deep"
        row = report["results"][0]
        row.update(
            coverage=coverage,
            coverage_details=dict(branches=branch),
            architecture=dict(edges=[dict(source="src", target=target)] * 2),
        )
    changes = compare_reports(old, new)["trends"]
    assert changes["metrics"] == [
        dict(
            check="js-dependencies", metric="coverage", before=78.5, after=80, delta=1.5
        )
    ]
    assert changes["dependencies"][0]["added"] == [dict(source="src", target="b")]
    assert changes["dependencies"][0]["removed"] == [dict(source="src", target="a")]


@pytest.mark.parametrize(
    "field,value",
    [
        ("profile", "quick"),
        ("source_unchanged", False),
        ("rule_set_version", "changed"),
    ],
)
def test_unknown_trends(field, value):
    """不同模式、快照失效或规则变化时不计算增减。

    Args:
        field: 待修改字段。
        value: 新值。
    """
    old, new = reports()
    for report in (old, new):
        report["profile"] = "full"
        report["results"][0]["tests"] = 1
    new[field] = value
    changes = compare_reports(old, new)["trends"]
    assert not changes["comparable"] and changes["metrics"] == []


def test_coverage_html(tmp_path):
    """逐行报告保留分支与命中次数并转义文件名。

    Args:
        tmp_path: 报告目录。
    """
    from code_supervisor.trends import coverage_page

    rows = [
        dict(
            file="a<b>.cpp",
            lines=[
                dict(line_number=3, count=0, branches=[dict(count=0)]),
                dict(line_number=5, count=1),
                {"gcovr/noncode": True, "count": 0},
            ],
        )
    ]
    coverage_page(rows, tmp_path)
    page = (tmp_path / "coverage.html").read_text()
    assert (
        "a&lt;b&gt;.cpp" in page
        and "已覆盖 1/2" in page
        and 'class="miss"' in page
        and "0/1" in page
    )


@pytest.mark.parametrize(
    "scenario", ["clean", "missing", "profile", "failed", "outside", "manual"]
)
def test_acceptance(tmp_path, monkeypatch, capsys, scenario):
    """修复判断受执行完整性限制，已有记录不可覆盖。

    Args:
        tmp_path: 临时报告目录。
        monkeypatch: 命令行替换器。
        capsys: 输出捕获器。
        scenario: 模拟复查条件。
    """
    import json
    import sys
    from code_supervisor.cli import main

    before, after = reports()
    for report in (before, after):
        report.update(
            profile="full",
            exit_code=0,
            inventory={"outside_source": []},
            completeness=dict(states={}),
        )
    before["exit_code"] = 1
    expected = "本次检查范围内通过"
    if scenario == "missing":
        before["results"].append(dict(id="test", status="pass"))
        expected = "证据不足"
    if scenario == "profile":
        after["profile"] = "quick"
        expected = "证据不足"
    if scenario == "failed":
        after["results"][0]["status"] = "fail"
        expected = "仍有问题"
    if scenario == "outside":
        after["inventory"]["outside_source"] = ["external/a.c"]
        expected = "待复核"
    if scenario == "manual":
        after["completeness"]["manual_review"] = [dict(check="manual", reason="待确认")]
        expected = "待复核"
    old, new, dest = tmp_path / "old", tmp_path / "new", tmp_path / "review.txt"
    old.write_text(json.dumps(before))
    new.write_text(json.dumps(after))
    monkeypatch.setattr(
        sys,
        "argv",
        ["supervisor", "compare", str(old), str(new), "--acceptance-report", str(dest)],
    )
    assert main() == 0
    review = json.loads(capsys.readouterr().out)["acceptance"]
    assert review["before_risk"]["priorities"] == {"P2": 1}
    assert review["verdict"] == expected
    assert review["verified_resolved"] == int(expected != "证据不足")
    assert expected in dest.read_text()
    assert main() == 2
