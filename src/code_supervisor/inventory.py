"""工程清单、检查能力与实际执行证据的核对。"""

from collections import Counter
import fnmatch
import hashlib
import re
from operator import itemgetter

from .adapters import REGISTRY, COMMON, OPTIONS
from .config import (
    CHECKS,
    AMBIGUOUS,
    EXCLUDED,
    pruned,
    source_language,
    tracked_sources,
)

INPUTS = {
    ".yaml",
    ".yml",
    ".xml",
    ".toml",
    ".ini",
    ".json",
    ".cfg",
    ".cmake",
    ".msg",
    ".srv",
    ".action",
    ".idl",
    ".launch",
    ".sh",
    ".lock",
    ".proto",
    ".xacro",
    ".urdf",
    ".sdf",
    ".in",
    ".tsx",
    ".bash",
    ".sql",
    ".properties",
    ".gradle",
    ".kts",
    ".conf",
}
JAVA_BUILD = {
    "pom.xml",
    "mvnw",
    "gradlew",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
}
BUILD = JAVA_BUILD | {
    "gradle.properties",
    "gradle-wrapper.properties",
    "maven-wrapper.properties",
    "CMakeLists.txt",
    "Makefile",
    "Dockerfile",
    ".clang-tidy",
    ".clang-format",
    ".flake8",
}


def capability_catalog():
    """按注册信息生成检查清单，不运行工具或推断项目通过状态。"""
    rows = []
    for name in sorted(CHECKS | REGISTRY.keys()):
        conditions = []
        if name in REGISTRY:
            _, _, language, profile, required = REGISTRY[name]
            settings = sorted(COMMON | OPTIONS[name])
            if not required:
                conditions.extend(
                    sorted(OPTIONS[name] & {"compile_database", "executable"})
                )
                if name == "parameter-docs":
                    conditions.append("javascript")
        else:
            language = "cpp" if name == "cpp-docs" else "python"
            profile = "quick"
            settings = []
            required = False
        rows.append(
            dict(
                id=name,
                language=language,
                default_profile=profile,
                command_gate=(
                    "required" if required else "conditional" if conditions else "none"
                ),
                command_conditions=conditions,
                settings=settings,
            )
        )
    return rows


def excluded_files(folder):
    """统计被剪枝的产物和第三方目录内可识别源码，跳过依赖缓存和链接。

    Args:
        folder: 被排除的目录。
    """
    for path in folder.iterdir():
        if path.is_symlink():
            continue
        if path.is_dir():
            if path.name not in EXCLUDED - AMBIGUOUS - {"vendor"}:
                yield from excluded_files(path)
        elif path.is_file() and source_language(path):
            yield path


def source_category(name, header=b""):
    """根据路径、文件命名和上游标识分类，不以分类豁免检查。

    Args:
        name: 工程相对路径。
        header: JavaScript 文件头部字节。
    """
    *parents, filename = name.lower().split("/")
    if set(parents).intersection(
        {
            "third_party",
            "third-party",
            "thirdparty",
            "external",
            "vendor",
            "vendors",
            "vendored",
            "_deps",
        }
    ) or any(
        directory in {"downloads", "download", "deps", "dependencies"}
        and child.endswith(("-src", "-source", "-sources"))
        for directory, child in zip(parents, parents[1:])
    ):
        return "third_party"
    if ".min." in filename or filename.endswith(("-min.js", "-min.mjs")):
        return "minified"
    if re.search(
        rb"\bclass\s+(?:GLTFLoader|DRACOLoader|FBXLoader|OBJLoader)\s+extends\s+THREE\.Loader\b"
        rb"|\bclass\s+(?:OrbitControls|TransformControls)\s+extends\s+THREE\.EventDispatcher\b"
        rb"|Copyright[^\r\n]*three\.js authors",
        header,
    ):
        return "third_party"
    if set(parents).intersection(
        {"public", "static", "three", "threejs", "three.js"}
    ) and filename in {
        "three.js",
        "three.module.js",
        "gltfloader.js",
        "dracoloader.js",
        "fbxloader.js",
        "objloader.js",
        "orbitcontrols.js",
        "transformcontrols.js",
    }:
        return "third_party"
    if (
        set(parents).intersection({"generated", "generated-sources", "__generated__"})
        or ".generated." in filename
        or filename.endswith((".pb.cc", ".pb.h", "_pb2.py"))
    ):
        return "generated"
    return "project"


def project_inventory(root, cfg, files, output):
    """在源码范围之外也查找工程输入，列出忽略的目录，不跟随链接。

    Args:
        root: 已解析的工程根目录。
        cfg: 已验证的项目配置。
        files: 原有源码选择器的结果。
        output: 本次独立证据目录。
    """
    hashes, omitted, excluded, other, packages, builds = {}, [], [], [], [], []
    groups = {}
    categories = {name: source_category(name) for name in files}
    languages = set(files.values())
    hints = set()
    tracked = tracked_sources(root)
    excluded_sources = []
    stack = [root]
    while stack:
        for path in sorted(stack.pop().iterdir()):
            if path == output:
                continue
            name = path.relative_to(root).as_posix()
            if path.is_symlink():
                excluded.append(name)
                continue
            if pruned(root, path, tracked):
                excluded.append(name)
                if path.is_file() and source_language(path):
                    excluded_sources.append(name)
                elif path.is_dir() and path.name not in EXCLUDED - AMBIGUOUS - {
                    "vendor"
                }:
                    excluded_sources.extend(
                        item.relative_to(root).as_posix()
                        for item in excluded_files(path)
                    )
                continue
            if path.is_dir():
                stack.append(path)
                continue
            if not path.is_file():
                continue
            language = source_language(path)
            if language:
                languages.add(language)
                if name not in files:
                    if any(
                        fnmatch.fnmatch(name, pattern) for pattern in cfg["exclude"]
                    ):
                        excluded.append(name)
                        excluded_sources.append(name)
                    else:
                        omitted.append(name)
                        directory = name.split("/", 1)[0] if "/" in name else "."
                        groups.setdefault((directory, language), []).append(name)
            elif (
                path.suffix.lower() not in INPUTS
                and path.name not in BUILD
                and not path.match("requirements*.txt")
            ):
                other.append(name)
                continue
            if files.get(name) == "java":
                source = path.read_bytes()
                if any(
                    token in source
                    for token in (
                        b"@RestController",
                        b"@FeignClient",
                        b"@RequestMapping",
                        b"@SpringBootApplication",
                    )
                ):
                    hints.add("spring")
                if path.stem.endswith(("DTO", "Dto")):
                    hints.add("dto")
            if path.name in {
                "compose.yml",
                "compose.yaml",
                "docker-compose.yml",
                "docker-compose.yaml",
            }:
                hints.add("compose")
            if path.suffix.lower() == ".sql":
                hints.add("sql")
            if path.name == "package.xml":
                packages.append(name)
            if path.name in BUILD or path.name in {"pyproject.toml", "package.json"}:
                builds.append(name)
            if files.get(name) == "java":
                hashes[name] = hashlib.sha256(source).hexdigest()
            else:
                with path.open("rb") as stream:
                    if (
                        files.get(name) == "javascript"
                        and categories[name] == "project"
                    ):
                        categories[name] = source_category(name, stream.read(8192))
                        stream.seek(0)
                    hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(
        languages=sorted(languages),
        source_categories=categories,
        feature_hints=sorted(hints),
        package_manifests=sorted(packages),
        build_files=sorted(builds),
        input_hashes=hashes,
        outside_source=sorted(omitted),
        scope_gaps=[
            dict(
                directory=directory,
                language=language,
                count=len(paths),
                example=min(paths),
            )
            for (directory, language), paths in sorted(groups.items())
        ],
        excluded=sorted(excluded),
        excluded_sources=sorted(excluded_sources),
        unclassified=sorted(other),
    )


def recommendations(report, states, configured):
    """仅依据当前选择的源码和工程清单推荐未配置能力。

    Args:
        report: 当前工程报告。
        states: 适用性和执行状态。
        configured: 已配置规则与命令标识集合。
    """
    inventory = report["inventory"]
    selected = set(report.get("files", {}).values())
    candidates = []
    if inventory.get("package_manifests"):
        candidates.append(
            ("ros2-packages", "发现 package.xml", "核实 ROS 2 包目录并配置 paths")
        )
        if selected & {"python", "cpp"}:
            candidates.append(
                (
                    "ros2-callbacks",
                    "ROS 包中可能存在回调",
                    "核对回调入口和 guard_locks，C++ 可指定 compile_database",
                )
            )
    if "python" in selected:
        candidates.extend(
            [
                ("python-cleanup", "已选 Python 源码", "检查异常处理和资源清理"),
                (
                    "python-lock-order",
                    "已选 Python 源码",
                    "存在共享锁时在 locks 列出锁名",
                ),
            ]
        )
    if "cpp" in selected:
        candidates.extend(
            [
                ("cpp-complexity", "已选 C/C++ 源码", "核对函数复杂度阈值"),
                (
                    "cpp-thread",
                    "已选 C/C++ 源码",
                    "有并发负载时配置 TSan 构建和测试命令",
                ),
            ]
        )
    if "java" in selected:
        candidates.append(
            ("java-static", "已选 Java 源码", "确认 JDK 和 Java 语言版本")
        )
        hints = set(inventory.get("feature_hints", []))
        if any(
            path.split("/")[-1] == "pom.xml"
            for path in inventory.get("build_files", [])
        ):
            candidates.extend(
                [
                    (
                        "java-quality",
                        "发现 Maven POM",
                        "核对模块输入与 Checkstyle、PMD、CPD、SpotBugs 配置",
                    ),
                    (
                        "java-coverage",
                        "发现 Maven POM",
                        "核对 JUnit、JaCoCo 报告及覆盖率门槛",
                    ),
                    ("java-mutation", "发现 Maven POM", "选择 PIT 测试范围和最低分数"),
                    (
                        "java-vulnerabilities",
                        "发现 Maven POM",
                        "仅在确认允许外发的公开 groupId 后启用公告查询",
                    ),
                ]
            )
        if any(
            path.lower().endswith(".sql") for path in inventory.get("input_hashes", {})
        ):
            candidates.append(
                (
                    "java-schema",
                    "发现 Java 和 SQL 文件",
                    "确认迁移顺序、SQLite 兼容性与 DTO 字段映射",
                )
            )
        if "spring" in hints:
            candidates.append(
                ("java-spring", "发现 Spring 注解线索", "配置服务、网关与 Mapper 契约")
            )
            if "javascript" in selected:
                candidates.append(
                    (
                        "java-http",
                        "同时发现前端和 Spring 注解",
                        "配置 frontend 与服务契约",
                    )
                )
        if "dto" in hints and selected & {"python", "javascript"}:
            candidates.append(
                (
                    "java-messages",
                    "发现 DTO 和其他语言源码",
                    "确认消息结构与本机测试命令",
                )
            )
    if "compose" in inventory.get("feature_hints", []):
        candidates.append(
            (
                "compose-links",
                "发现 Compose 配置",
                "存在 Nginx 代理时核对服务、端口和网络",
            )
        )
    if "javascript" in selected:
        if any(
            path.split("/")[-1] == "package-lock.json"
            for path in inventory.get("input_hashes", {})
        ):
            candidates.append(
                (
                    "npm-lock",
                    "发现 npm 锁文件",
                    "按模块核对依赖声明、锁定版本和摘要格式",
                )
            )
        candidates.append(("eslint", "已选前端源码", "确认 ESLint 配置和项目依赖"))
    if any(
        gap["directory"] in {"vendor", "external", "third_party"}
        for gap in inventory.get("scope_gaps", [])
    ):
        candidates.append(
            (
                "third-party",
                "范围外目录可能包含第三方源码",
                "确认归属后登记 directory 和 packages",
            )
        )
    return [
        dict(
            check=name,
            reason=reason,
            action=action,
            profile=REGISTRY[name][3],
            requires_commands=REGISTRY[name][4],
        )
        for name, reason, action in candidates
        if name not in configured and states.get(name) == "not-configured"
    ]


def reconcile_results(cfg, results):
    """每个配置项都应有唯一结果，缺失或重复时保留原始证据并阻断。

    Args:
        cfg: 已验证配置。
        results: 本轮各执行器的结果列表。
    """
    counts = Counter(row["id"] for row in results)
    configured = set(cfg["checks"]) | {item["id"] for item in cfg["commands"]}
    for name in sorted(configured):
        if counts[name] != 1:
            results.append(
                dict(
                    id=name,
                    status="error",
                    selected=True,
                    reason=f"已配置检查应有唯一结果，实际收到 {counts[name]} 条",
                    result_count=counts[name],
                )
            )


def completeness(cfg, report):
    """分开统计配置、结果、适用性与人工审查，不把未配置项作为通过。

    Args:
        cfg: 已验证的项目配置。
        report: 含工程清单与实际结果的报告。
    """
    languages = report["inventory"]["languages"]
    checks = {name: row[2] for name, row in REGISTRY.items()}
    checks.update({name: "cpp" if name == "cpp-docs" else "python" for name in CHECKS})
    configured = set(cfg["checks"]) | {cmd["id"] for cmd in cfg["commands"]}
    states, manual = {}, []
    for name, language in checks.items():
        applicable = not language or language in languages
        if name.startswith("ros2-"):
            applicable = bool(report["inventory"].get("package_manifests"))
        states[name] = "not-configured" if applicable else "not-applicable"
    for row in report["results"]:
        name = row["id"]
        status = row["status"]
        if status == "error" and row.get("missing_tool"):
            status = "missing-tool"
        states[name] = status
        for item in row.get("exceptions", []):
            if isinstance(item, dict) and "人工" in item.get("reason", ""):
                manual.append(dict(item, check=name))
    risks = {
        "主进程资源峰值": ("resource-monitor", None),
        "资源持续增长": ("resource-monitor", "growth_limits"),
        "多轮稳定性": ("stability", None),
        "故障恢复时限": ("stability", "recovery_ms"),
    }
    if "python" in languages:
        risks["Python 锁顺序"] = ("python-lock-order", None)
        risks["Python 异常与清理"] = ("python-cleanup", None)
    if "cpp" in languages:
        risks["C++ 线程竞争"] = ("cpp-thread", None)
    gaps = {}
    for label, (name, option) in risks.items():
        state = states[name]
        if label == "故障恢复时限" and any(
            states[check] in {"pass", "fail"}
            and cfg.get("settings", {}).get(check, {}).get("recovery_ms")
            for check in ("acceptance", "resource-monitor")
        ):
            continue
        if state in {"pass", "fail"}:
            if not option or cfg.get("settings", {}).get(name, {}).get(option):
                continue
            state = "not-configured"
        gaps[label] = dict(check=name, option=option, status=state)
    capabilities = (
        "business-contracts",
        "acceptance",
        "java-http",
        "java-schema",
        "java-messages",
        "java-coverage",
        "java-mutation",
        "js-coverage",
        "js-mutation",
        "mutator",
        "cpp-coverage",
        "cpp-mutation",
        "npm-lock",
    )
    evidence = {
        name: states[name]
        for name in capabilities
        if states.get(name, "not-applicable") != "not-applicable"
    }
    counts = Counter(states.values())
    completed = sum(states.get(name) in {"pass", "fail"} for name in configured)
    selected = len(report.get("files", {}))
    available = selected + len(report["inventory"].get("outside_source", []))
    coverage = {
        "configured_checks": dict(covered=completed, total=len(configured)),
        "source_files": dict(covered=selected, total=available),
    }
    for item in coverage.values():
        item["percent"] = (
            round(100 * item["covered"] / item["total"], 2) if item["total"] else None
        )
    return dict(
        configured=len(configured),
        completed=completed,
        coverage=coverage,
        counts=dict(counts),
        states=dict(sorted(states.items())),
        manual_review=manual,
        runtime_gaps=gaps,
        business_evidence=evidence,
        recommendations=recommendations(report, states, configured),
    )


def summary_lines(report):
    """生成终端、文本与网页共用的范围摘要。

    Args:
        report: 包含清单与检查状态的完整报告。
    """
    info, inventory = report["completeness"], report["inventory"]
    lines = [
        f"工程语言 {' / '.join(inventory['languages'])}，包清单 {len(inventory['package_manifests'])}，输入指纹 {len(inventory['input_hashes'])}",
        f"已配置 {info['configured']}，完成 {info['completed']}，人工核对 {len(info['manual_review'])}，源码范围外 {len(inventory['outside_source'])}",
    ]
    if "module_plan" in report:
        lines.append(
            f"识别 {len(report['module_plan'])} 个源码或构建目录，按最近清单归组"
        )
        for module in report["module_plan"]:
            lines.append(
                "  模块 "
                + module["directory"]
                + " · "
                + (", ".join(module["manifests"]) or "无构建清单")
                + " · "
                + (str(module["sources"]) if module["sources"] else "无选中源码")
            )
    if "java" in inventory["languages"]:
        builds = [
            r
            for r in report.get("results", [])
            if r["id"].startswith(("maven-verify", "gradle-build", "java-build"))
        ]
        lines.append(
            "Java 构建记录 "
            + (
                ", ".join(r["id"] + "=" + r["status"] for r in builds)
                or "未识别标准构建记录，请核对自定义命令"
            )
        )
        lines.append(
            "静态语法检查不能证明编译成功。完成率只计算已配置项，构建成功也需另核对测试数量。"
        )
    for key, label in (
        ("configured_checks", "已配置检查完成率"),
        ("source_files", "可识别源码纳入率（不含排除项）"),
    ):
        if key in info.get("coverage", {}):
            metric = info["coverage"][key]
            rate = (
                f"{metric['percent']:.2f}%"
                if metric["percent"] is not None
                else "无可用分母"
            )
            lines.append(f"{label} {metric['covered']}/{metric['total']}  {rate}")
    lines.append(
        f"单独排除的可识别源码 {len(inventory.get('excluded_sources', []))} 个（不遍历依赖、缓存和符号链接）"
    )
    gaps = inventory.get("scope_gaps", [])
    if gaps:
        lines.append(
            "源码遗漏提示：核对以下文件归属，将应检查的路径加入 source 后用 --strict-scope 复查。"
        )
        for gap in sorted(gaps, key=itemgetter("count"), reverse=True)[:10]:
            lines.append(
                f"范围外 {gap['directory']!r}  {gap['language']} {gap['count']} 个，例 {gap['example']!r}"
            )
        if len(gaps) > 10:
            lines.append(
                f"其余 {len(gaps) - 10} 组见 report.json 的 inventory.scope_gaps"
            )
    for status, label in (
        ("pass", "通过"),
        ("fail", "发现问题"),
        ("error", "执行错误"),
        ("missing-tool", "缺少工具"),
        ("not-run", "未执行"),
        ("not-configured", "候选能力未配置"),
        ("not-applicable", "不适用"),
    ):
        names = [key for key, value in info["states"].items() if value == status]
        if names:
            lines.append(f"{label} {len(names)} 项  " + ", ".join(names))
    for item in info.get("recommendations", []):
        mode = item["profile"] + (
            " --run-commands" if item["requires_commands"] else ""
        )
        lines.append(
            f"建议核对 {item['check']} ({mode})  {item['reason']}，{item['action']}"
        )
    gaps = [
        f"{name} ({state})"
        for name, state in info.get("business_evidence", {}).items()
        if state not in {"pass", "fail"}
    ]
    if gaps:
        lines.append("业务契约、依赖和测试证据缺口 " + "、".join(gaps))
        lines.append("未发现 P0、P1 不能证明业务没有严重缺陷。请按项目适用性补充检查。")
    for label, item in info.get("runtime_gaps", {}).items():
        target = item["check"]
        if item["option"]:
            target += "." + item["option"]
        lines.append(f"运行风险检查缺口 {label}  {target} ({item['status']})")
    return lines
