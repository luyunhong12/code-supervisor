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
