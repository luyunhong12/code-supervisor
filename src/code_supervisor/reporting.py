"""可移植报告、历史差异与运行环境诊断。"""

from collections import Counter, defaultdict
import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from .config import JS_SUFFIXES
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
    for row in diagnostic_rows(report):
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


def module_changes(before, after):
    """比较同工程两次模块计划，不从范围变化推断问题已修复。

    Args:
        before: 旧报告。
        after: 新报告。
    """
    if (
        not before.get("root")
        or before["root"] != after.get("root")
        or not all("module_plan" in row for row in (before, after))
    ):
        return None
    old = {row["directory"]: row for row in before["module_plan"]}
    new = {row["directory"]: row for row in after["module_plan"]}
    return dict(
        added=sorted(new.keys() - old.keys()),
        removed=sorted(old.keys() - new.keys()),
        changed=sorted(key for key in old.keys() & new.keys() if old[key] != new[key]),
    )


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
        module_changes=module_changes(before, after),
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
    for row in diagnostic_rows(report):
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
            if "sources" in issue:
                result["properties"] = {
                    "sources": issue["sources"],
                    "issue_id": issue["issue_id"],
                }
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
                (result.stdout.strip() or result.stderr)
                .decode(errors="replace")
                .strip()
                .splitlines()
            )
            row.update(
                available=result.returncode == 0 and bool(lines),
                version=" ".join(lines[:3])[:250],
                returncode=result.returncode,
            )
            if name in {"java", "javac"} and lines and result.returncode == 0:
                version = re.search(
                    r'(?:version "|^(?:java|openjdk|javac) )(?:1\.)?(\d+)', lines[0]
                )
                if not version or int(version[1]) < 17:
                    row.update(
                        available=False,
                        reason="Java 检查器需要可识别的 JDK 17 或以上版本",
                    )
            if result.returncode:
                row["reason"] = f"版本查询退出码 {result.returncode}"
            elif not lines:
                row["reason"] = "版本查询没有有效输出"
        except (OSError, subprocess.TimeoutExpired) as exc:
            row.update(available=False, reason=str(exc))
    return row


def verify_gcov(rows):
    """核对 GNU 编译器和覆盖率工具的主版本，避免误读发行版编号。

    Args:
        rows: 已执行版本查询的工具记录。
    """
    pair = {
        row["tool"]: row
        for row in rows
        if row["tool"] in {"g++", "gcov"} and row["available"]
    }
    if len(pair) != 2:
        return
    for name, row in pair.items():
        match = re.match(
            re.escape(name) + r" (?:\([^)]*\) )?(\d+)\.\d+", row.get("version", "")
        )
        if not match:
            row["compatibility_warning"] = "无法解析 GNU 主版本，需人工核对 g++ 和 gcov"
            continue
        row["gnu_major"] = int(match[1])
    compiler = pair["g++"].get("gnu_major")
    coverage = pair["gcov"].get("gnu_major")
    if compiler and coverage and compiler != coverage:
        pair["gcov"].update(
            available=False,
            reason=f"gcov {coverage} 与 g++ {compiler} 主版本不一致，请选用同版本的覆盖率工具",
        )


def doctor(language="all", verify=False, project=None):
    """按语言列出工具和包是否可发现，不冒充真实功能测试。

    Args:
        language: python、cpp、java 或 all；仅要求所选工具链。
        verify: 是否执行外部工具的版本探针。
        project: 可选的 Java 工程目录，按实际构建入口检查环境。
    """
    rows = []
    executables = {
        "java": ("java", "javac", "mvn"),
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
        "java": (),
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
    if language == "java" and project is not None:
        from .detect import java_builds

        launchers = {item["argv"][0] for item in java_builds(project)}
        if not launchers:
            rows.append(
                dict(
                    tool="java-build",
                    available=False,
                    reason="未找到 Maven 或 Gradle 入口，请核对自定义构建",
                )
            )
        tools = ["java", "javac"]
        for launcher in sorted(launchers):
            if launcher.startswith("./"):
                path = project / launcher
                rows.append(
                    dict(
                        tool=launcher,
                        available=path.is_file() and os.access(path, os.X_OK),
                        source="wrapper",
                        note="仅核对执行权限，未运行工程脚本",
                    )
                )
            else:
                tools.append(launcher)
        executables["java"] = tuple(tools)
    groups = ("python", "cpp", "java") if language == "all" else (language,)
    for name in dict.fromkeys(name for group in groups for name in executables[group]):
        try:
            rows.append(executable_info(name, verify))
        except CheckError as exc:
            rows.append(dict(tool=name, available=False, reason=str(exc)))
    for name in dict.fromkeys(name for group in groups for name in packages[group]):
        try:
            rows.append(
                dict(
                    tool=name, version=importlib.metadata.version(name), available=True
                )
            )
        except importlib.metadata.PackageNotFoundError:
            rows.append(
                dict(tool=name, available=False, reason="当前 Python 环境未安装该包")
            )
    if verify and "cpp" in groups:
        verify_gcov(rows)
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0 if all(row["available"] for row in rows) else 2


def diagnostic_rows(report):
    """按位置、规则、消息和出现序号跨关联检查配对，保留原始检查结果。

    Args:
        report: 包含原始诊断的报告。
    """
    rows = []
    matched = {}
    for row in report["results"]:
        name = row["id"]
        java = name in {"java-spring", "java-http"}
        if not java and name not in {"frontend-docs", "parameter-docs"}:
            rows.append(row)
            continue
        seen = Counter()
        findings = []
        for issue in row.get("findings", []):
            if (
                name == "parameter-docs"
                and Path(issue["file"]).suffix not in JS_SUFFIXES
            ):
                findings.append(issue)
                continue
            key = (
                issue["file"],
                issue["line"],
                issue.get("column"),
                issue["rule"],
                issue["message"],
                issue.get("severity"),
                json.dumps(issue.get("exception"), sort_keys=True),
            )
            seen[key] += 1
            identity = ("java", *key, seen[key]) if java else (*key, seen[key])
            if identity in matched:
                matched[identity]["sources"].append(name)
                continue
            identifier = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
            item = dict(issue, sources=[name], issue_id=identifier)
            matched[identity] = item
            findings.append(item)
        rows.append(
            dict(row, findings=findings, raw_count=len(row.get("findings", [])))
        )
    return rows


EXTERNAL_CATEGORIES = {"third_party", "minified", "generated"}


def finding_kind(check, rule):
    """按证据类型分组，文档规则不与功能风险混排。

    Args:
        check: 检查器名称。
        rule: 具体诊断规则。
    """
    if (
        rule == "BLACK-FORMAT"
        or (
            check == "ruff"
            and re.fullmatch(r"E(?:401|402|501|70[1-4])|W[23]\d\d|I00[12]", rule)
        )
        or re.fullmatch(
            r"CHECKSTYLE-(?:Indentation|LineLength|FileTabCharacter|WhitespaceAfter|WhitespaceAround|EmptyLineSeparator|NeedBraces|LeftCurly|RightCurly)Check",
            rule,
        )
    ):
        return "formatting"
    if check == "ruff" and re.fullmatch(r"D\d{3}", rule):
        return "documentation"
    if rule == "ESLINT-CONFIG-WARNING":
        return "configuration"
    if rule.endswith("-PARSE") or rule == "JS-INTEGER-PRECISION":
        return "functional"
    if check in {
        "parameter-docs",
        "frontend-docs",
        "cpp-docs",
        "python-docs",
    } or rule.startswith("JAVA-DOC-"):
        return "documentation"
    return "functional"


def diagnostic_summary(report):
    """按源码类别汇总去重后的诊断，不改变门禁结果。

    Args:
        report: 本次检查的完整结果。
    """
    categories = report.get("inventory", {}).get("source_categories", {})
    raw = sum(len(row.get("findings", [])) for row in report["results"])
    counts = Counter()
    kinds = Counter()
    for row in diagnostic_rows(report):
        for issue in row.get("findings", []):
            category = categories.get(issue["file"], "other")
            counts[category] += 1
            if category not in EXTERNAL_CATEGORIES:
                kinds[finding_kind(row["id"], issue["rule"])] += 1
    return dict(
        raw=raw,
        unique=counts.total(),
        duplicates=raw - counts.total(),
        by_category=dict(counts),
        project_total=kinds.total(),
        project_by_kind=dict(kinds),
        external_total=counts.total() - kinds.total(),
    )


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
        "CTEST-ABNORMAL",
        "ASAN",
        "LSAN",
        "UBSAN",
        "RECOVERY-TIMEOUT",
        "ROS-BLOCKING",
    }
    risks = []
    categories = report.get("inventory", {}).get("source_categories", {})
    for row in diagnostic_rows(report):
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
        if status == "fail" and not row.get("findings") and not row.get("raw_count"):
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
                    kind=finding_kind(name, item["rule"]),
                    check=name,
                    rule=item["rule"],
                    file=item["file"],
                    line=item["line"],
                    message=item["message"],
                    **{
                        key: item[key]
                        for key in ("sources", "issue_id", "column")
                        if key in item
                    },
                    **(
                        {"category": categories[item["file"]]}
                        if item["file"] in categories
                        else {}
                    ),
                )
            )
    for item in report.get("completeness", {}).get("manual_review", []):
        risks.append(
            dict(
                priority="P3",
                category=categories.get(item.get("file"), "other"),
                kind="review",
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
        item.get("category") in EXTERNAL_CATEGORIES,
        item.get("kind") in {"documentation", "configuration", "formatting"},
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
        project_priorities=dict(
            Counter(
                item["priority"]
                for item in report["risks"]
                if item.get("category") not in EXTERNAL_CATEGORIES
            )
        ),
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
    counts = risk.get("project_priorities", risk["priorities"])
    lines.append(
        "项目风险条数（含文档与人工复核）  "
        + "  ".join(
            f"{level} {counts.get(level,0)}" for level in ("P0", "P1", "P2", "P3")
        )
    )
    if risk["candidates"]:
        lines.append(
            f"另有 {len(risk['candidates'])} 项候选能力待确认适用性，未计为通过。"
        )
    return lines


def repair_review(before, after, changes):
    """汇总修复前后证据，保留未执行项、范围外文件和人工审查边界。

    Args:
        before: 修复前的项目报告。
        after: 修复后的项目报告。
        changes: 两次检查的可比性和诊断差异。
    """
    reasons = []
    if not changes["snapshots_valid"] or changes["scope_changed"]:
        reasons.append("快照、项目范围、规则或工具证据不可比")
    if not before.get("profile") or before.get("profile") != after.get("profile"):
        reasons.append("检查模式不同或未知")
    for label, report in (("修复前", before), ("修复后", after)):
        if report.get("exit_code") not in (0, 1) or not report["results"]:
            reasons.append(label + "报告为空或执行不完整")
        for row in report["results"]:
            if row.get("selected", True) and row["status"] not in (
                "pass",
                "fail",
                "not-applicable",
            ):
                reasons.append(label + "未完成 " + row["id"])
    old = {r["id"] for r in before["results"] if r["status"] in ("pass", "fail")}
    current = {
        r["id"]
        for r in after["results"]
        if r.get("selected", True) and r["status"] in ("pass", "fail")
    }
    if not current or old - current:
        reasons.append(
            "没有有效复查结果或缺少原检查项 " + ", ".join(sorted(old - current))
        )
    if changes["unverified"]:
        reasons.append("存在未验证的诊断变化")
    risk = project_risk(dict(after, risks=risk_list(after)))
    for report in (before, after):
        if not isinstance(
            report.get("inventory", {}).get("outside_source"), list
        ) or not isinstance(report.get("completeness", {}).get("states"), dict):
            reasons.append("缺少工程清单或检查完整性证据")
            break
    previous_risk = project_risk(dict(before, risks=risk_list(before)))
    totals = diagnostic_summary(after)
    remaining = totals["unique"]
    if reasons:
        verdict = "证据不足"
    elif (
        remaining or risk["checks"]["failed"] or changes["added"] or after["exit_code"]
    ):
        verdict = "仍有问题"
    elif risk["manual"] or risk["outside_source"] or risk["checks"]["deferred"]:
        verdict = "待复核"
    else:
        verdict = "本次检查范围内通过"
    return dict(
        verdict=verdict,
        reasons=reasons,
        remaining=remaining,
        project_remaining=totals["project_total"],
        external_remaining=totals["external_total"],
        risk=risk,
        before_risk=previous_risk,
        verified_resolved=0 if reasons else len(changes["resolved"]),
        pending=len(changes["unverified"])
        + (len(changes["resolved"]) if reasons else 0),
    )


def repair_text(before, after, changes):
    """生成人工可读的修复验收记录。

    Args:
        before: 修复前报告。
        after: 修复后报告。
        changes: 含验收判断的比较结果。
    """
    review = changes["acceptance"]
    lines = [
        "项目修复验收",
        f"项目 {after.get('root','未知')}",
        f"模式 {before.get('profile')} → {after.get('profile')}",
        f"结论 {review['verdict']}",
        f"已验证消失 {review['verified_resolved']}，新增 {len(changes['added'])}，待验证 {review['pending']}，当前诊断 {review['remaining']}（项目 {review['project_remaining']}，外部及生成 {review['external_remaining']}）",
        *review["reasons"],
    ]
    for level in ("P0", "P1", "P2", "P3"):
        prior = review["before_risk"]["priorities"].get(level, 0)
        latest = review["risk"]["priorities"].get(level, 0)
        lines.append(f"{level} 全量风险条数 {prior} → {latest}")
    for item in changes["statuses"]:
        lines.append(f"检查变化 {item['id']}  {item['before']} → {item['after']}")
    for key, label in (
        ("added", "新增"),
        ("resolved", "待验证" if review["reasons"] else "已验证消失"),
        ("unverified", "待验证"),
    ):
        for item in changes[key]:
            lines.append(
                f"{label} {item['file']}:{item['line']} [{item['rule']}] {item['message']}"
            )
    lines.extend(risk_overview(dict(project_risk=review["risk"])))
    lines.append("按诊断出现次数匹配，具体修复对象和未覆盖行为仍需人工核实。")
    return "\n".join(lines) + "\n"
