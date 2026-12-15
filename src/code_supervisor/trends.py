"""比较同一范围两次检查产生的数值指标及静态依赖关系。"""

import math


def metrics(row):
    """提取有明确单位的标量，保留包与检查器的维度。

    Args:
        row: 单项检查结果。
    """
    values = {
        key: row[key]
        for key in ("coverage", "tests", "tests_skipped", "tests_failed", "score")
        if key in row
    }
    for field in ("coverage_details", "package_coverage", "peaks", "recovery_ms"):
        for key, value in (row.get(field) or {}).items():
            values[f"{field}.{key}"] = value
    for key, summary in (row.get("metrics") or {}).items():
        if isinstance(summary, dict):
            for statistic in ("minimum", "peak"):
                values[f"metrics.{key}.{statistic}"] = summary.get(statistic)
    return {
        key: value
        for key, value in values.items()
        if type(value) in {float, int} and math.isfinite(value)
    }


def edges(row):
    """读取嵌入报告的边，缺少数据时返回未知。

    Args:
        row: 依赖检查结果。
    """
    items = row.get("dependency_edges", (row.get("architecture") or {}).get("edges"))
    if not isinstance(items, list):
        return None
    return {(edge["source"], edge["target"]) for edge in items}


def trends(previous, current, comparable):
    """只对范围、策略及快照一致且两轮完成的检查计算变化。

    Args:
        previous: 基线检查结果索引。
        current: 新检查结果索引。
        comparable: 两份报告的身份和范围是否可比。
    """
    changes = []
    dependencies = []
    unavailable = []
    for name in sorted(previous.keys() | current.keys()):
        old = previous.get(name, {})
        new = current.get(name, {})
        if not comparable or not all(
            row.get("selected", True) and row.get("status") in {"pass", "fail"}
            for row in (old, new)
        ):
            unavailable.append(name)
            continue
        left, right = metrics(old), metrics(new)
        for key in sorted(left.keys() & right.keys()):
            changes.append(
                dict(
                    check=name,
                    metric=key,
                    before=left[key],
                    after=right[key],
                    delta=round(right[key] - left[key], 6),
                )
            )
        before, after = edges(old), edges(new)
        if before is not None and after is not None:
            dependencies.append(
                dict(
                    check=name,
                    added=[dict(source=a, target=b) for a, b in sorted(after - before)],
                    removed=[
                        dict(source=a, target=b) for a, b in sorted(before - after)
                    ],
                )
            )
        elif before is not None or after is not None:
            unavailable.append(name)
    return dict(
        comparable=comparable,
        metrics=changes,
        dependencies=dependencies,
        unavailable=unavailable,
    )


def coverage_page(rows, output):
    """生成无需读取项目源码的逐文件覆盖率明细。

    Args:
        rows: 已筛选的 gcovr 数据。
        output: 本轮覆盖率证据目录。
    """
    from html import escape

    path = output / "coverage.html"
    with path.open("w", encoding="utf-8") as stream:
        stream.write(
            """<!doctype html><html lang="zh"><meta charset="utf-8">
<title>逐行覆盖率</title><style>
body{font:16px/1.65 system-ui;max-width:70rem;margin:3rem auto;padding:0 1rem;color:#143045}
summary{cursor:pointer;padding:.6rem;background:#eef4f7;margin:.5rem 0}
table{width:100%;text-align:left;border-collapse:collapse}th,td{padding:.2rem .7rem;border-bottom:1px solid #ddd}
.miss{background:#ffebe5;color:#902600}</style>
<h1>逐行覆盖率</h1><p>展开文件查看可执行行。红色行表示本轮未覆盖或缺少执行计数，次数不代表断言有效。</p>"""
        )
        for row in rows:
            lines = [
                line for line in row["lines"] if not line.get("gcovr/noncode", False)
            ]
            covered = sum(line.get("count", 0) > 0 for line in lines)
            stream.write(
                f'<details><summary>{escape(row["file"])} · 已覆盖 {covered}/{len(lines)} 行</summary>'
            )
            stream.write(
                "<table><tr><th>行号</th><th>执行次数</th><th>已覆盖分支 / 总数</th></tr>"
            )
            for line in lines:
                branches = line.get("branches", [])
                label = (
                    f"{sum(branch['count']>0 for branch in branches)}/{len(branches)}"
                    if branches
                    else "—"
                )
                style = "" if line.get("count", 0) > 0 else ' class="miss"'
                stream.write(
                    f'<tr{style}><td>{escape(str(line.get("line_number","未知")))}</td><td>{escape(str(line.get("count","未知")))}</td><td>{label}</td></tr>'
                )
            stream.write("</table></details>")
        stream.write("</html>")
    return str(path)
