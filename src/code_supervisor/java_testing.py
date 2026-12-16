"""在独立 Maven 副本中核对测试、行覆盖率及 PIT 变异结果。"""

from collections import Counter
import re

from .checks import finding
from .java_quality import production_modules, read_xml
from .process import execute, junit_counts
from .tasks import CheckError, snapshot


def run_maven(root, options, output, goals):
    """在本次副本中执行固定目标。

    Args:
        root: 原始工程根目录。
        options: 副本输入及超时设置。
        output: 新建的证据目录。
        goals: Maven 参数列表。
    """
    work = snapshot(root, output, options)
    if not (work / "pom.xml").is_file():
        raise CheckError("缺少根 pom.xml")
    return work, execute(
        ["mvn", "-B", "-ntp", *goals],
        work,
        output / "maven.log",
        options.get("timeout", 900),
        finding_codes=(),
    )


def line_counts(report, source, expected, missing):
    """从逐行证据计算覆盖率，核对模块汇总。

    Args:
        report: JaCoCo 报告根元素。
        source: 模块生产源码目录的相对路径。
        expected: 扫描范围内需要覆盖的文件集合。
        missing: 接收未覆盖行位置的列表。
    """
    seen = set()
    hits = set()
    lines = set()
    for package in report.findall("package"):
        for file in package.findall("sourcefile"):
            name = (source / package.attrib["name"] / file.attrib["name"]).as_posix()
            if name in seen or name not in expected:
                raise CheckError(f"JaCoCo 范围外或重复文件 {name}")
            seen.add(name)
            for row in file.findall("line"):
                key = (name, int(row.attrib["nr"]))
                covered, missed = int(row.attrib["ci"]), int(row.attrib["mi"])
                if (
                    key in lines
                    or key[1] <= 0
                    or min(covered, missed) < 0
                    or not covered + missed
                ):
                    raise CheckError("JaCoCo 行记录无效")
                lines.add(key)
                if covered:
                    hits.add(key)
                else:
                    missing.append(dict(file=name, line=key[1]))
    counters = report.findall("counter[@type='LINE']")
    if (
        seen != expected
        or not lines
        or len(counters) != 1
        or int(counters[0].attrib["covered"]) != len(hits)
        or int(counters[0].attrib["missed"]) != len(lines) - len(hits)
    ):
        raise CheckError("JaCoCo 文件集或逐行统计不完整")
    return len(hits), len(lines)


def coverage(root, files, options, output):
    """校验依赖收敛、Surefire 测试和各模块的 JaCoCo 行覆盖率。

    Args:
        root: Maven 工程根目录。
        files: 本次扫描的源码列表。
        options: 副本、超时和模块最低行覆盖率。
        output: 本轮检查证据目录。
    """
    modules = production_modules(root, files, options)
    agent = "org.jacoco:jacoco-maven-plugin:0.8.12:"
    work, result = run_maven(
        root,
        options,
        output,
        [
            "-Denforcer.rules=dependencyConvergence",
            "-Denforcer.skip=false",
            "org.apache.maven.plugins:maven-enforcer-plugin:3.5.0:enforce",
            agent + "prepare-agent",
            "test",
            agent + "report",
        ],
    )
    if result["status"] != "pass":
        return result
    log = (output / "maven.log").read_text(errors="replace")
    if log.count("DependencyConvergence passed") < len(modules):
        raise CheckError("缺少依赖收敛检查证据")
    totals = Counter()
    rates = {}
    issues = []
    missing = []
    hits = lines = 0
    for module, expected in modules.items():
        target = work / module / "target"
        suites = list((target / "surefire-reports").glob("TEST-*.xml"))
        if not suites:
            raise CheckError(f"{module} 缺少 Surefire 测试报告")
        for suite in suites:
            counts = junit_counts(read_xml(suite, "testsuite"))
            if not counts["tests"] or counts["disabled"] or counts["skipped"]:
                raise CheckError(f"{suite.name} 存在跳过或空测试")
            totals.update(counts)
        report = read_xml(target / "site/jacoco/jacoco.xml", "report")
        hit, size = line_counts(report, module / "src/main/java", expected, missing)
        hits += hit
        lines += size
        rate = rates[str(module)] = 100 * hit / size
        if rate < options.get("minimum", 80):
            issues.append(
                finding(
                    str(module / "pom.xml"),
                    1,
                    "JAVA-COVERAGE",
                    f"模块行覆盖率 {rate:.2f}% 未达标",
                )
            )
    failures = totals["failures"] + totals["errors"]
    return dict(
        result,
        status="fail" if issues or failures else "pass",
        findings=issues,
        tests=totals["tests"],
        tests_failed=failures,
        tests_skipped=0,
        coverage=100 * hits / lines,
        package_coverage=rates,
        coverage_details=dict(branches=None, functions=None, uncovered_lines=missing),
    )


def mutation(root, files, options, output):
    """按模块核对 PIT 变异明细，仅计入实际被测试杀死的变异。

    Args:
        root: Maven 工程根目录。
        files: 本次扫描的源码列表。
        options: 输入、超时及最低杀死率。
        output: 本轮证据目录。
    """
    modules = production_modules(root, files, options)
    work, result = run_maven(
        root,
        options,
        output,
        [
            "test-compile",
            "org.pitest:pitest-maven:1.17.4:mutationCoverage",
            "-DoutputFormats=XML",
            "-DtimestampedReports=false",
        ],
    )
    if result["status"] != "pass":
        return result
    rates = {}
    summaries = []
    issues = []
    for module, expected in modules.items():
        report = read_xml(
            work / module / "target/pit-reports/mutations.xml", "mutations"
        )
        rows = report.findall("mutation")
        if not rows:
            raise CheckError(f"{module} 缺少 PIT 变异")
        killed = 0
        for row in rows:
            package = (row.findtext("mutatedClass") or "").rpartition(".")[0]
            path = (
                module
                / "src/main/java"
                / package.replace(".", "/")
                / row.findtext("sourceFile")
            )
            if path.as_posix() not in expected or int(row.findtext("lineNumber")) < 1:
                raise CheckError("PIT 位置不在生产源码范围内")
            state = row.attrib["status"]
            if (
                state not in {"KILLED", "SURVIVED", "NO_COVERAGE"}
                or row.attrib["detected"] != str(state == "KILLED").lower()
            ):
                raise CheckError(f"PIT 状态不完整 {state}")
            if state == "KILLED" and (
                not row.findtext("killingTest")
                or int(row.attrib["numberOfTestsRun"]) < 1
            ):
                raise CheckError("PIT 缺少杀死变异的测试")
            killed += int(state == "KILLED")
        summaries.append((len(rows), killed))
        rate = rates[str(module)] = 100 * killed / len(rows)
        if rate < options.get("minimum", 80):
            issues.append(
                finding(
                    str(module / "pom.xml"),
                    1,
                    "JAVA-MUTATION",
                    f"PIT 杀死率 {rate:.2f}% 未达标",
                )
            )
    log = (output / "maven.log").read_text(errors="replace")
    totals = re.findall(r">> Generated (\d+) mutations Killed (\d+)", log)
    if sorted(summaries) != sorted((int(a), int(b)) for a, b in totals):
        raise CheckError("PIT 变异明细与运行汇总不一致")
    return dict(
        result,
        status="fail" if issues else "pass",
        findings=issues,
        mutation_rates=rates,
        scope="PIT 模块杀死率 " + ", ".join(f"{k} {v:.2f}%" for k, v in rates.items()),
    )
