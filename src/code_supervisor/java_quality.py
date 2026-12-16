"""在新建的 Maven 工程副本中核对四种质量工具的 XML 证据。"""

from pathlib import Path
from xml.etree import ElementTree

from .checks import finding
from .process import execute
from .tasks import CheckError, selected_files, snapshot

GOALS = [
    "org.apache.maven.plugins:maven-checkstyle-plugin:3.6.0:checkstyle",
    "org.apache.maven.plugins:maven-pmd-plugin:3.26.0:pmd",
    "org.apache.maven.plugins:maven-pmd-plugin:3.26.0:cpd",
    "com.github.spotbugs:spotbugs-maven-plugin:4.9.3.0:spotbugs",
]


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


def production_modules(root, files, options):
    """按标准 Maven 源码目录划分待验证模块。

    Args:
        root: 工程根目录。
        files: 扫描范围内的源码和语言。
        options: 可选的生产源码列表。
    """
    modules: dict[Path, set[str]] = {}
    for name in selected_files(root, files, options, "java"):
        parts = Path(name).parts
        for index in range(len(parts) - 3):
            if parts[index : index + 3] == ("src", "main", "java"):
                modules.setdefault(Path(*parts[:index]), set()).add(name)
                break
        else:
            if "files" in options or "/src/test/java/" not in "/" + name:
                raise CheckError(f"仅支持 Maven 标准生产源码目录：{name}")
    if not modules:
        raise CheckError("缺少 src/main/java 生产源码")
    return modules


def quality(root, files, options, output):
    """执行 Maven 编译与四种报告目标，失败或不完整时拒绝通过。

    Args:
        root: 受信任的 Maven 工程根目录。
        files: 扫描器发现的源码映射。
        options: 需要复制的输入、超时和可选源码集。
        output: 本轮新建的证据目录。
    """
    modules = production_modules(root, files, options)
    work = snapshot(root, output, options)
    for name in ["pom.xml", "supervisor-checkstyle.xml", "supervisor-pmd.xml"]:
        if not (work / name).is_file():
            raise CheckError(f"构建输入缺少 {name}")
    result = execute(
        [
            "mvn",
            "-B",
            "-ntp",
            f"-Dcheckstyle.config.location={work / 'supervisor-checkstyle.xml'}",
            "-DminimumTokens=100",
            "compile",
            *GOALS,
        ],
        work,
        output / "maven.log",
        options.get("timeout", 900),
        finding_codes=(),
    )
    if result["status"] != "pass":
        return result
    issues = [
        issue
        for module, names in modules.items()
        for issue in module_findings(work, module, names)
    ]
    return dict(
        result,
        status="fail" if issues else "pass",
        findings=issues,
        files=sorted(set().union(*modules.values())),
        scope="标准 Maven 生产源码；Checkstyle 和 CPD 核对文件集，PMD 仅列违规，SpotBugs 检查编译后的类。",
    )
