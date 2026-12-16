"""解析质量、覆盖率与缺陷证据，不执行构建命令。"""

from pathlib import Path
from xml.etree import ElementTree

from ..checks import finding
from ..tasks import CheckError


def read_xml(path, expected):
    """核对报告根元素，统一处理 PMD 的 XML 命名空间。

    Args:
        path: 当前副本中应生成的 XML 文件路径。
        expected: 该工具报告应有的根标签。
    """
    if path.is_symlink() or not path.is_file():
        raise CheckError(f"缺少本次生成的报告 {path}")
    root = ElementTree.parse(path).getroot()
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
        if (
            node.tag in {"error", "configerror", "processingError"}
            and expected != "checkstyle"
        ):
            raise CheckError(f"{path.name} 包含工具错误：{node.attrib}")
    if root.tag != expected:
        raise CheckError(f"报告格式错误 {path}")
    return root


def spotbugs_findings(report, source):
    """核对字节码分析完整性并提取缺陷。

    Args:
        report: SpotBugs 的 BugCollection 元素。
        source: 模块中相对工程根目录的生产源码目录。
    """
    errors = report.find("Errors")
    summary = report.find("FindBugsSummary")
    bugs = report.findall("BugInstance")
    if (
        errors is None
        or errors.get("errors") != "0"
        or errors.get("missingClasses") != "0"
        or summary is None
        or int(summary.attrib["total_classes"]) <= 0
        or int(summary.attrib["total_bugs"]) != len(bugs)
    ):
        raise CheckError("SpotBugs 类缺失、分析错误或缺陷统计不完整")
    for bug in bugs:
        location = bug.find("SourceLine[@sourcepath]")
        if location is None:
            location = bug.find(".//SourceLine[@sourcepath]")
        name = source.as_posix()
        line = 1
        if location is not None:
            path = Path(location.attrib["sourcepath"])
            if path.is_absolute() or ".." in path.parts:
                raise CheckError("SpotBugs 源码路径越界")
            name = (source / path).as_posix()
            line = max(1, int(location.get("start", "1")))
        code = bug.attrib["type"]
        yield finding(
            name,
            line,
            "SPOTBUGS-" + code,
            "字节码缺陷：" + (bug.findtext("LongMessage") or code),
        )


def module_findings(work, module, expected):
    """按模块核对实际生效的规则、扫描集合和四份报告。

    Args:
        work: 本次隔离构建根目录。
        module: 模块相对于构建根目录的路径。
        expected: 本模块生产源码相对路径集合。
    """
    target = work / module / "target"
    if not target.resolve().is_relative_to(work):
        raise CheckError("Maven 报告目录越界")
    for original, copied in [
        ("supervisor-checkstyle.xml", "checkstyle-checker.xml"),
        ("supervisor-pmd.xml", "pmd/rulesets/001-supervisor-pmd.xml"),
    ]:
        if (work / original).read_bytes() != (target / copied).read_bytes():
            raise CheckError(f"{module} 未使用指定的 {original}")
    style = read_xml(target / "checkstyle-result.xml", "checkstyle")
    pmd = read_xml(target / "pmd.xml", "pmd")
    cpd = read_xml(target / "cpd.xml", "pmd-cpd")
    bugs = read_xml(target / "spotbugsXml.xml", "BugCollection")

    def relative(path):
        """校验工具返回的生产源码路径。

        Args:
            path: 报告中原始文件名。
        """
        name = Path(path).resolve().relative_to(work).as_posix()
        if name not in expected:
            raise CheckError(f"报告中存在范围外源码 {name}")
        return name

    for report, attr in [(style, "name"), (cpd, "path")]:
        names = [relative(node.attrib[attr]) for node in report.findall("file")]
        if set(names) != expected or len(names) != len(expected):
            raise CheckError(f"{module} 的 {report.tag} 记录重复或漏扫")
    for file in style.findall("file"):
        for error in file.findall("error"):
            yield finding(
                relative(file.attrib["name"]),
                int(error.get("line", "1")),
                "CHECKSTYLE-" + error.attrib["source"].split(".")[-1],
                "编码规范：" + error.attrib["message"],
            )
    for file in pmd.findall("file"):
        for issue in file.findall("violation"):
            yield finding(
                relative(file.attrib["name"]),
                int(issue.attrib["beginline"]),
                "PMD-" + issue.attrib["rule"],
                "代码质量：" + (issue.text or "").strip(),
            )
    for block in cpd.findall("duplication"):
        locations = block.findall("file")
        if len(locations) < 2:
            raise CheckError("CPD 重复片段位置不完整")
        for item in locations:
            yield finding(
                relative(item.attrib["path"]),
                int(item.attrib["line"]),
                "CPD-DUPLICATE",
                f"重复代码共 {block.attrib['tokens']} 个词法单元，涉及 {len(locations)} 处。",
            )
    yield from spotbugs_findings(bugs, module / "src/main/java")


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


def branch_counts(report, source, missing):
    """从 JaCoCo 行记录交叉核对分支统计。无分支时不产生虚假百分比。

    Args:
        report: 当前模块的 JaCoCo XML 根元素。
        source: 模块源码目录。
        missing: 接收未命中分支的行和计数。
    """
    hits = misses = 0
    for package in report.findall("package"):
        for file in package.findall("sourcefile"):
            name = (source / package.attrib["name"] / file.attrib["name"]).as_posix()
            for row in file.findall("line"):
                if ("cb" in row.attrib) != ("mb" in row.attrib):
                    raise CheckError("JaCoCo 分支字段缺失")
                hit = int(row.get("cb", "0"))
                miss = int(row.get("mb", "0"))
                if min(hit, miss) < 0:
                    raise CheckError("JaCoCo 分支计数为负数")
                hits += hit
                misses += miss
                if miss:
                    missing.append(
                        dict(file=name, line=int(row.attrib["nr"]), missed=miss)
                    )
    counters = report.findall("counter[@type='BRANCH']")
    if (hits or misses or counters) and (
        len(counters) != 1
        or int(counters[0].attrib["covered"]) != hits
        or int(counters[0].attrib["missed"]) != misses
    ):
        raise CheckError("JaCoCo 分支汇总与逐行记录不一致")
    return hits, hits + misses
