"""可移植报告、历史差异与运行环境诊断。"""

from collections import Counter, defaultdict
import importlib.metadata
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from .tasks import CheckError, tool
from .trends import trends


def issue_key(check, issue):
    """按检查器、路径、规则和消息识别诊断；行号变化不制造新问题。

    Args:
        check: 诊断所属的检查器标识。
        issue: 含文件、规则、消息和行号的诊断映射。
    """
    return (check, issue["file"], issue["rule"], issue["message"])


def issue_groups(report):
    """按稳定诊断键分组，保留同类诊断的全部出现次数。

    Args:
        report: 包含各检查器诊断的报告映射。
    """
    groups = defaultdict(list)
    for row in report["results"]:
        for issue in row.get("findings", []):
            groups[issue_key(row["id"], issue)].append(issue)
    return groups


def unmatched_occurrences(before, after):
    """优先匹配同一行的出现次数，再将剩余配对视为行号移动。

    同类诊断没有定义级标识时无法证明具体哪个对象被修复；返回位置供人工复核。

    Args:
        before: 同一诊断键在一份报告中的全部出现项。
        after: 另一份报告中同一诊断键的全部出现项。
    """
    lines = Counter(issue["line"] for issue in after)
    unmatched = []
    for issue in before:
        if lines[issue["line"]]:
            lines[issue["line"]] -= 1
        else:
            unmatched.append(issue)
    moved = min(len(unmatched), sum(lines.values()))
    return unmatched[moved:]


def valid_snapshot(report):
    """只有明确标记未变化且没有快照错误的报告才可验证诊断消失。

    Args:
        report: 待核对快照有效性的报告。
    """
    return report.get("source_unchanged") is True and not any(
        row["id"] == "snapshot" and row["status"] != "pass" for row in report["results"]
    )


def configuration_scope(results):
    """读取参数检查实际扫描的配置清单，缺少证据时保守返回未知。

    Args:
        results: 按检查器名称索引的报告结果。
    """
    row = results.get("parameter-docs")
    if row is None:
        return []
    names = row.get("configuration_files")
    if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
        return None
    return sorted(names)


def compare_reports(before, after):
    """比较同项目有效报告的诊断次数，未知身份或无效快照只保留待验证项。

    Args:
        before: 较早一次检查的完整报告映射。
        after: 较新一次检查的完整报告映射。
    """
    old, new = issue_groups(before), issue_groups(after)
    previous = {row["id"]: row for row in before["results"]}
    current = {row["id"]: row for row in after["results"]}
    scope_changed = not before.get("root") or any(
        before.get(field) is None or before.get(field) != after.get(field)
        for field in ("root", "files", "config_sha256")
    )
    old_configs, new_configs = configuration_scope(previous), configuration_scope(
        current
    )
    # 双方都未知时不能视为相同；单方未知已由不相等覆盖。
    scope_changed |= old_configs is None or old_configs != new_configs
    policy_changed = any(
        before.get(field) != after.get(field)
        for field in (
            "policy_hashes",
            "rule_set_version",
            "version",
            "toolchain",
            "exceptions_sha256",
        )
    )
    policy_unknown = "policy_hashes" not in before or "policy_hashes" not in after
    scope_changed |= policy_changed or policy_unknown
    # 检查器自己的范围、规则和架构哈希也属于证据，不能只比较 TOML 文件名。
    for name in previous.keys() & current.keys():
        old_row, new_row = previous[name], current[name]
        for field in ("configured_options", "files"):
            if old_row.get(field) != new_row.get(field):
                scope_changed = True
        if (old_row.get("architecture") or {}).get("policy_sha256") != (
            new_row.get("architecture") or {}
        ).get("policy_sha256"):
            scope_changed = True
    snapshots_valid = valid_snapshot(before) and valid_snapshot(after)
    added, resolved, unverified = [], [], []
    for key in sorted(old.keys() | new.keys()):
        prior, latest = old.get(key, []), new.get(key, [])
        added.extend(unmatched_occurrences(latest, prior))
        missing = unmatched_occurrences(prior, latest)
        check = current.get(key[0], {})
        verified = (
            check.get("status") in {"pass", "fail"}
            and check.get("selected", True)
            and not scope_changed
            and snapshots_valid
        )
        (resolved if verified else unverified).extend(missing)
    return dict(
        added=added,
        resolved=resolved,
        unverified=unverified,
        trends=trends(
            previous,
            current,
            snapshots_valid
            and not scope_changed
            and before.get("profile") is not None
            and before.get("profile") == after.get("profile"),
        ),
        statuses=[
            dict(
                id=name,
                before=previous.get(name, {}).get("status"),
                after=current.get(name, {}).get("status"),
            )
            for name in sorted(previous.keys() | current.keys())
            if previous.get(name, {}).get("status")
            != current.get(name, {}).get("status")
        ],
        scope_changed=scope_changed,
        snapshots_valid=snapshots_valid,
        policy_changed=policy_changed,
        policy_unknown=policy_unknown,
        note="差异按诊断次数比较；项目或范围不一致、快照无效及检查未完成时归入unverified。行号移动配对及具体修复对象仍需复核。",
    )


def sarif(report):
    """转换带位置诊断为 SARIF，另以通知保留错误和未执行项。

    Args:
        report: 包含检查结果、范围和运行元信息的报告映射。
    """
    results, notifications = [], []
    root = Path(report["root"])
    for row in report["results"]:
        if row["status"] in {"error", "not-run"}:
            notifications.append(
                dict(
                    level="error" if row.get("selected", True) else "note",
                    message=dict(
                        text=row["id"] + ": " + row.get("reason", row["status"])
                    ),
                )
            )
        for issue in row.get("findings", []):
            result = dict(
                ruleId=row["id"] + "/" + issue["rule"],
                level=(
                    issue.get("severity")
                    if issue.get("severity") in {"error", "warning", "note"}
                    else "warning"
                ),
                message=dict(text=issue["message"]),
            )
            if issue.get("exception"):
                result["suppressions"] = [
                    dict(
                        kind="external",
                        status="accepted",
                        justification=issue["exception"]["reason"],
                    )
                ]
            name = issue["file"]
            if name:
                path = Path(name)
                if path.is_absolute() and path.is_relative_to(root):
                    name = str(path.relative_to(root))
                uri = Path(name).as_uri() if Path(name).is_absolute() else quote(name)
                result["locations"] = [
                    dict(
                        physicalLocation=dict(
                            artifactLocation=dict(uri=uri),
                            region=dict(startLine=max(1, int(issue["line"]))),
                        )
                    )
                ]
            results.append(result)
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            dict(
                tool=dict(
                    driver=dict(name="code-supervisor", version=report["version"])
                ),
                results=results,
                invocations=[
                    dict(
                        executionSuccessful=report["exit_code"] != 2,
                        toolExecutionNotifications=notifications,
                    )
                ],
            )
        ],
    }


def executable_info(name, verify):
    """标记工具来源，可选运行版本探针。

    Args:
        name: 工具名称。
        verify: 是否允许执行版本查询。
    """
    path = Path(tool(name))
    managed = Path(__file__).resolve().parents[2] / ".tools"
    source = "PATH"
    if path.parent == Path(sys.executable).parent:
        source = "interpreter"
    elif path.is_relative_to(managed):
        source = "managed"
    row = dict(tool=name, path=str(path), source=source, available=True)
    if source == "PATH" and set(path.parts) & {".venv", ".generated", "venv", ".tools"}:
        row["warning"] = "来自外部项目环境，请确认路径"
    if verify:
        try:
            result = subprocess.run(
                [str(path), "--version"], capture_output=True, timeout=20
            )
            lines = (
                (result.stdout or result.stderr)
                .decode(errors="replace")
                .strip()
                .splitlines()
            )
            row.update(
                available=result.returncode == 0 and bool(lines),
                version=" ".join(lines[:3])[:250],
                returncode=result.returncode,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            row.update(available=False, reason=str(exc))
    return row


def doctor(language="all", verify=False):
    """按语言列出工具和包是否可发现，不冒充真实功能测试。

    Args:
        language: python、cpp 或 all；仅要求所选工具链。
        verify: 是否执行外部工具的版本探针。
    """
    rows = []
    executables = {
        "python": ("pyright", "bandit", "pip-audit"),
        "cpp": (
            "cmake",
            "ctest",
            "g++",
            "gcov",
            "doxygen",
            "clang-tidy",
            "gcovr",
            "jscpd",
            "node",
        ),
    }
    packages = {
        "python": (
            "black",
            "ruff",
            "PyYAML",
            "tomlkit",
            "pytest",
            "crapper",
            "dryer",
            "mutator",
            "coverage",
            "detect-secrets",
            "hypothesis",
        ),
        "cpp": ("lizard", "tree-sitter", "tree-sitter-c", "tree-sitter-cpp"),
    }
    groups = ("python", "cpp") if language == "all" else (language,)
    for name in dict.fromkeys(name for group in groups for name in executables[group]):
        try:
            rows.append(executable_info(name, verify))
        except CheckError:
            rows.append(dict(tool=name, available=False))
    for name in dict.fromkeys(name for group in groups for name in packages[group]):
        try:
            rows.append(
                dict(
                    tool=name, version=importlib.metadata.version(name), available=True
                )
            )
        except importlib.metadata.PackageNotFoundError:
            rows.append(dict(tool=name, available=False))
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0 if all(row["available"] for row in rows) else 2


def risk_list(report):
    """按处理顺序汇总未完成检查、实际诊断和人工核对，不改变门禁。

    Args:
        report: 本轮检查报告。
    """
    urgent = {
        "LOCK-CYCLE",
        "RESOURCE-LIMIT",
        "RESOURCE-GROWTH",
        "RESOURCE-DRIFT",
        "TSAN",
        "ASAN",
        "LSAN",
        "UBSAN",
        "RECOVERY-TIMEOUT",
        "ROS-BLOCKING",
    }
    risks = []
    for row in report["results"]:
        name = row["id"]
        status = row["status"]
        if status in {"error", "not-run"} and row.get("selected", True):
            risks.append(
                dict(
                    priority="P0",
                    check=name,
                    rule="INCOMPLETE",
                    message=row.get("reason") or "请先恢复检查并重新获取证据",
                )
            )
        if status == "fail" and not row.get("findings"):
            risks.append(
                dict(
                    priority="P1",
                    check=name,
                    rule="FAILED",
                    message=row.get("reason") or "检查失败，请查看原始日志",
                )
            )
        for item in row.get("findings", []):
            priority = (
                "P1"
                if item["rule"] in urgent or item.get("severity") == "error"
                else "P2"
            )
            if item.get("exception"):
                priority = "P3"
            risks.append(
                dict(
                    priority=priority,
                    check=name,
                    rule=item["rule"],
                    file=item["file"],
                    line=item["line"],
                    message=item["message"],
                )
            )
    for item in report.get("completeness", {}).get("manual_review", []):
        risks.append(
            dict(
                priority="P3",
                check=item["check"],
                rule=item.get("rule", "MANUAL"),
                file=item.get("file", ""),
                line=item.get("line", 1),
                message=item["reason"],
            )
        )
    return sorted(risks, key=risk_order)


def risk_order(item):
    """按处理优先级、检查器和源码位置稳定排序。

    Args:
        item: 一条风险记录，执行错误可能缺少源码位置。
    """
    return (
        item["priority"],
        item["check"],
        item.get("file") or "",
        item.get("line") or 0,
    )


def project_risk(report):
    """按本次实际结果划分检查状态，门禁例外仍保留原始失败。

    Args:
        report: 已生成逐条风险的工程报告。
    """
    groups = {
        name: []
        for name in (
            "passed",
            "failed",
            "errors",
            "blocked",
            "deferred",
            "inapplicable",
        )
    }
    labels = {
        "pass": "passed",
        "fail": "failed",
        "error": "errors",
        "not-applicable": "inapplicable",
    }
    exceptions = []
    for row in report["results"]:
        status = row["status"]
        group = labels.get(
            status, "blocked" if row.get("selected", True) else "deferred"
        )
        groups[group].append(row["id"])
        if row.get("gate_status") == "pass" and status == "fail":
            exceptions.append(row["id"])
    info = report.get("completeness", {})
    inventory = report.get("inventory", {})
    return dict(
        checks=groups,
        accepted_failures=exceptions,
        priorities=dict(Counter(item["priority"] for item in report["risks"])),
        candidates=sorted(
            name
            for name, state in info.get("states", {}).items()
            if state == "not-configured"
        ),
        outside_source=len(inventory.get("outside_source", [])),
        excluded_entries=len(inventory.get("excluded", [])),
        unclassified=len(inventory.get("unclassified", [])),
        manual=sum(item["priority"] == "P3" for item in report["risks"]),
    )


def risk_overview(report):
    """生成人工复查清单，区分执行阻断、模式外项目和未配置候选。

    Args:
        report: 含本轮综合风险分类和逐条证据的报告。
    """
    risk = report["project_risk"]
    lines = [
        "项目风险概览",
        f"范围外源码 {risk['outside_source']}，排除条目 {risk['excluded_entries']}，未分类文件 {risk['unclassified']}，待人工复核 {risk['manual']} 条",
    ]
    for group, label in (
        ("errors", "执行错误"),
        ("blocked", "应执行但未执行"),
        ("failed", "检查发现问题"),
        ("deferred", "本模式未选择"),
        ("inapplicable", "不适用"),
        ("passed", "执行通过"),
    ):
        names = risk["checks"][group]
        lines.append(
            f"{label} {len(names)} 项" + ("  " + ", ".join(names) if names else "")
        )
    if risk["accepted_failures"]:
        lines.append("其中门禁例外已接受  " + ", ".join(risk["accepted_failures"]))
    counts = risk["priorities"]
    lines.append(
        "风险条数  "
        + "  ".join(
            f"{level} {counts.get(level,0)}" for level in ("P0", "P1", "P2", "P3")
        )
    )
    if risk["candidates"]:
        lines.append(
            f"另有 {len(risk['candidates'])} 项候选能力待确认适用性，未计为通过。"
        )
    return lines
