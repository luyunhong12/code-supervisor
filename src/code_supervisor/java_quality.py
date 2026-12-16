"""在隔离副本中运行 Maven 质量检查，保持原有适配器入口。"""

from .java.evidence import (
    module_findings,
    read_xml as read_xml,
    spotbugs_findings as spotbugs_findings,
)
from .java.project import production_modules
from .process import execute
from .tasks import CheckError, snapshot

GOALS = [
    "org.apache.maven.plugins:maven-checkstyle-plugin:3.6.0:checkstyle",
    "org.apache.maven.plugins:maven-pmd-plugin:3.26.0:pmd",
    "org.apache.maven.plugins:maven-pmd-plugin:3.26.0:cpd",
    "com.github.spotbugs:spotbugs-maven-plugin:4.9.3.0:spotbugs",
]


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
