"""按最近的工程清单归组源码，展示本轮的执行证据和待办。"""

from collections import Counter
from html import escape
from pathlib import PurePosixPath

LANGUAGE_RULES = {
    "python": [
        "python-cleanup",
        "python-lock-order",
        "pyright",
        "mutator",
        "vulnerabilities",
    ],
    "javascript": [
        "eslint",
        "npm-lock",
        "js-types",
        "js-coverage",
        "js-dependencies",
        "js-mutation",
        "js-vulnerabilities",
    ],
    "cpp": [
        "cpp-build",
        "clang-tidy",
        "cpp-coverage",
        "cpp-sanitizers",
        "cpp-thread",
        "cpp-mutation",
    ],
    "java": [
        "java-static",
        "java-quality",
        "java-coverage",
        "java-mutation",
        "java-vulnerabilities",
    ],
}


def module_plan(report):
    """划分本次源码归属，记录工程级规则状态，不推定各模块已验证。

    Args:
        report: 带输入清单和检查完成度的报告。
    """
    inventory = report["inventory"]
    markers = set(inventory["build_files"] + inventory["package_manifests"])
    modules = {}
    for marker in sorted(markers):
        path = PurePosixPath(marker)
        if path.name in {
            ".flake8",
            ".clang-tidy",
            ".clang-format",
            "gradle.properties",
            "gradle-wrapper.properties",
            "maven-wrapper.properties",
            "gradlew",
            "mvnw",
        }:
            continue
        modules.setdefault(str(path.parent), []).append(path.name)
    counts = {}
    for file, language in report["files"].items():
        folder = next(
            (str(p) for p in PurePosixPath(file).parents if str(p) in modules), "."
        )
        counts.setdefault(folder, Counter())[language] += 1
    states = report["completeness"]["states"]
    rows = []
    for folder in sorted(counts.keys() | modules.keys()):
        languages = counts.get(folder, {})
        markers_here = modules.get(folder, [])
        checks = {item for lang in languages for item in LANGUAGE_RULES.get(lang, [])}
        if "package.xml" in markers_here:
            checks.update(
                [
                    "ros2-packages",
                    "ros2-graph",
                    "ros2-launch",
                    "ros2-callbacks",
                    "ros2-lifecycle",
                ]
            )
        if "java" in languages and "spring" in inventory["feature_hints"]:
            checks.add("java-spring")
            if "javascript" in inventory["languages"]:
                checks.add("java-http")
        if "java" in languages and "sql" in inventory["feature_hints"]:
            checks.add("java-schema")
        rows.append(
            dict(
                directory=folder,
                manifests=markers_here,
                sources=dict(languages),
                project_checks={
                    name: states.get(name, "unknown") for name in sorted(checks)
                },
            )
        )
    return rows


def overview(report):
    """渲染离线报告，所有项目输入均作为普通文本转义。

    Args:
        report: 本轮完整报告。
    """
    title = {0: "已执行范围通过", 1: "发现问题", 2: "未完整执行或执行出错"}.get(
        report["exit_code"], "请复核"
    )
    parts = [
        """<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>工程检查报告</title><style>body{max-width:76rem;margin:2rem auto;padding:1rem;color:#183449;font:16px/1.65 system-ui}
pre{white-space:pre-wrap}body,td{overflow-wrap:anywhere}table{width:100%;border-collapse:collapse;table-layout:fixed}th,td{padding:.6rem;border-bottom:1px solid #cddce3;text-align:left;vertical-align:top}th{background:#eaf5f5}summary{cursor:pointer;font-weight:bold}a{color:#075f63}h1{font-size:1.6rem}</style><h1>工程检查报告 · """,
        title,
        "</h1>",
    ]
    parts.append(
        "<p>模式 "
        + escape(report["profile"])
        + " · 选中 "
        + str(len(report["files"]))
        + " 份源码 · <a href='#detail'>查看完整记录</a></p>"
    )
    for row in report["results"]:
        if row["status"] in {"error", "fail", "not-run"} and row.get("selected", True):
            parts.append(
                "<p><strong>"
                + escape(row["id"])
                + "</strong> · "
                + escape(str(row.get("reason") or row["status"]))
                + "</p>"
            )
    if report.get("module_plan"):
        parts.append(
            "<h2>模块与待办</h2><p>按最近清单归组。规则状态来自整个工程，不能证明模块单独通过。无选中源码的目录请核对是否为聚合或部署模块。</p><table><tr><th>目录和清单</th><th>已选源码</th><th>建议复核的工程规则</th></tr>"
        )
        for module in report["module_plan"]:
            sources = (
                ", ".join(
                    f"{key} × {value}" for key, value in module["sources"].items()
                )
                or "无选中源码"
            )
            gaps = [
                key + " · " + value
                for key, value in module["project_checks"].items()
                if value != "pass"
            ]
            parts.append(
                "<tr><td>"
                + escape(module["directory"])
                + "<br>"
                + escape(", ".join(module["manifests"]))
                + "</td><td>"
                + escape(sources)
                + "</td><td>"
                + ("<br>".join(map(escape, gaps)) or "请核对实际构建范围")
                + "</td></tr>"
            )
        parts.append("</table>")
    parts.append("<h2 id='detail'>完整记录</h2><pre>")
    return "".join(parts)
