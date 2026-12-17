"""精确诊断例外：保留原始结果，禁止豁免执行错误和质量度量失败。"""

from datetime import date
import hashlib
import json

WAIVABLE = {
    "python-docs",
    "cpp-docs",
    "frontend-docs",
    "eslint",
    "ruff",
    "parameter-docs",
}


def fingerprint(check, issue):
    """计算含位置的精确诊断标识，源码行移动后需要重新审核。

    Args:
        check: 检查器标识。
        issue: 原始诊断。
    """
    values = [check] + [issue.get(key) for key in ("file", "line", "rule", "message")]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def apply_exceptions(results, path, today=None):
    """附加例外审计记录；只允许明确的诊断规则豁免，不改写原始状态。

    Args:
        results: 待标注结果列表。
        path: 例外 JSON 文件或 None。
        today: 测试注入的日期，默认当前 UTC 日期。
    """
    from datetime import datetime, timezone

    today = today or datetime.now(timezone.utc).date()
    for row in results:
        for issue in row.get("findings", []):
            issue["fingerprint"] = fingerprint(row["id"], issue)
    if path is None:
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "exceptions"}
        or type(data["version"]) is not int
        or data["version"] != 1
        or not isinstance(data["exceptions"], list)
    ):
        raise ValueError("例外文件必须包含 version=1 和 exceptions 列表")
    seen, errors, accepted = set(), [], []
    for item in data["exceptions"]:
        required = {"id", "check", "fingerprint", "owner", "reason", "expires"}
        if (
            not isinstance(item, dict)
            or set(item) != required
            or any(
                not isinstance(item[k], str) or not item[k].strip() for k in required
            )
        ):
            raise ValueError(
                "例外必须包含非空 id/check/fingerprint/owner/reason/expires，禁止未知字段"
            )
        identity = (item["check"], item["fingerprint"])
        if item["id"] in seen or identity in seen:
            raise ValueError("重复例外 id 或诊断")
        seen.update((item["id"], identity))
        if item["check"] not in WAIVABLE:
            raise ValueError("此检查不允许豁免：" + item["check"])
        if date.fromisoformat(item["expires"]) < today:
            errors.append(item["id"] + ": 例外已到期")
            continue
        row = next((r for r in results if r["id"] == item["check"]), None)
        if (
            row is None
            or not row.get("selected", True)
            or row["status"] in {"not-run", "not-applicable"}
        ):
            errors.append(item["id"] + ": 无法验证例外对应检查")
            continue
        matches = [
            issue
            for issue in row.get("findings", [])
            if issue["fingerprint"] == item["fingerprint"]
        ]
        if (
            row["status"] != "fail"
            or len(matches) != 1
            or (
                matches
                and matches[0].get("rule")
                in {
                    "ESLINT-PARSE-OR-CONFIG",
                    "ESLINT-CONFIG-WARNING",
                    "JS-PARSE",
                    "JS-DOC-PARSE",
                }
            )
        ):
            errors.append(item["id"] + ": 例外未精确匹配一条失败诊断，应移除或重新审核")
            continue
        matches[0]["exception"] = dict(item)
        accepted.append(item)
    for row in results:
        findings = row.get("findings", [])
        if (
            row["id"] in WAIVABLE
            and row["status"] == "fail"
            and findings
            and all("exception" in issue for issue in findings)
            and not row.get("unparsed_files")
        ):
            row["gate_status"] = "pass"
    results.append(
        dict(
            id="exceptions",
            status="fail" if errors else "pass",
            accepted=accepted,
            reason="；".join(errors) or "例外已精确匹配，原始诊断仍保留",
        )
    )
