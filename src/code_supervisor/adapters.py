"""高级检查注册、配置校验和状态调度，不将未执行检查当作通过。"""

import importlib
import math
import re
import time

# 模块、函数、语言、默认模式、是否执行项目代码或网络请求。
REGISTRY = {
    "npm-lock": ("npm_lock", "verify", "javascript", "quick", False),
    "java-schema": ("schema", "schema", "java", "full", True),
    "load-test": ("load_test", "load_test", None, "deep", True),
    "compose-links": ("compose_links", "compose", None, "quick", False),
    "twin-assets": ("twin_assets", "assets", None, "quick", False),
    "java-messages": ("telemetry", "messages", "java", "full", True),
    "java-http": ("http_contracts", "http", "java", "full", True),
    "java-spring": ("spring", "spring", "java", "quick", False),
    "java-vulnerabilities": (
        "java_advisories",
        "vulnerabilities",
        "java",
        "deep",
        True,
    ),
    "java-coverage": ("java_testing", "coverage", "java", "full", True),
    "java-mutation": ("java_testing", "mutation", "java", "deep", True),
    "java-quality": ("java_quality", "quality", "java", "full", True),
    "java-static": ("java", "java_static", "java", "quick", False),
    "third-party": ("vendor_audit", "audit", None, "full", False),
    "config-contracts": ("config_contracts", "contracts", None, "full", False),
    "ros2-lifecycle": ("lifecycle", "lifecycle", None, "full", False),
    "python-cleanup": ("cleanup", "cleanup", "python", "full", False),
    "python-lock-order": ("lock_order", "check", "python", "full", False),
    "ros2-callbacks": ("ros_callbacks", "callbacks", None, "full", False),
    "resource-monitor": ("resources", "monitor", None, "deep", True),
    "ros2-launch": ("ros_graph", "launch", "python", "full", False),
    "ros2-graph": ("ros_graph", "graph", None, "full", False),
    "ros2-parameters": ("ros", "ros_parameters", None, "full", False),
    "stability": ("acceptance", "stability", None, "stability", True),
    "ros2-packages": ("ros", "ros_packages", None, "full", False),
    "js-complexity": ("frontend_quality", "complexity", "javascript", "quick", True),
    "js-duplicates": ("frontend_quality", "duplicates", "javascript", "full", True),
    "js-coverage": ("frontend_quality", "coverage", "javascript", "full", True),
    "js-types": ("frontend_quality", "types", "javascript", "full", True),
    "js-dependencies": ("frontend_quality", "dependencies", "javascript", "full", True),
    "js-vulnerabilities": (
        "frontend_quality",
        "vulnerabilities",
        "javascript",
        "full",
        True,
    ),
    "js-mutation": ("frontend_quality", "mutation", "javascript", "deep", True),
    "frontend-docs": ("frontend", "frontend_docs", "javascript", "quick", True),
    "eslint": ("frontend", "eslint", "javascript", "quick", True),
    "parameter-docs": ("parameter_docs", "parameter_docs", None, "quick", False),
    "pyright": ("audit", "pyright", "python", "full", False),
    "dependencies": ("audit", "dependencies", None, "full", False),
    "security": ("audit", "security", "python", "full", False),
    "secrets": ("audit", "secrets", None, "full", False),
    "vulnerabilities": ("audit", "vulnerabilities", None, "full", True),
    "crapper": ("quality", "crapper", "python", "full", True),
    "dryer": ("quality", "dryer", "python", "full", False),
    "mutator": ("quality", "mutator", "python", "deep", True),
    "doxygen": ("native", "doxygen", "cpp", "full", False),
    "cpp-build": ("native", "cpp_build", "cpp", "full", True),
    "clang-tidy": ("native", "clang_tidy", "cpp", "full", True),
    "cpp-coverage": ("native", "cpp_coverage", "cpp", "full", True),
    "cpp-sanitizers": ("native", "sanitizers", "cpp", "deep", True),
    "cpp-thread": ("native", "sanitizers", "cpp", "deep", True),
    "cpp-complexity": ("native", "cpp_complexity", "cpp", "full", False),
    "cpp-duplicates": ("native", "cpp_duplicates", "cpp", "full", False),
    "cpp-mutation": ("native", "cpp_mutation", "cpp", "deep", True),
    "runtime-dependencies": (
        "runtime_contracts",
        "runtime_dependencies",
        None,
        "deep",
        True,
    ),
    "business-contracts": (
        "runtime_contracts",
        "business_contracts",
        None,
        "full",
        True,
    ),
    "acceptance": ("acceptance", "acceptance", None, "full", True),
}
COMMON = {"profile", "timeout", "files"}
NATIVE = {"inputs", "cmake_source", "configure_args", "jobs"}
MULTI_PACKAGE = NATIVE | {"colcon_packages"}
OPTIONS = {
    "npm-lock": {"paths"},
    "java-schema": {"migrations", "dto", "columns", "response", "table", "release"},
    "load-test": {"inputs", "argv", "workers", "runs", "p95_ms"},
    "compose-links": {"compose", "nginx", "proxy"},
    "twin-assets": {"paths"},
    "java-messages": {"inputs", "argv", "dto", "release"},
    "java-http": {"release", "contract", "frontend", "nginx", "compose"},
    "java-spring": {"release", "contract"},
    "java-vulnerabilities": {"inputs", "public_groups"},
    "java-coverage": {"inputs", "minimum"},
    "java-mutation": {"inputs", "minimum"},
    "java-quality": {"inputs"},
    "java-static": {"release", "javadoc"},
    "third-party": {"directory", "packages"},
    "config-contracts": {"config", "rules"},
    "ros2-lifecycle": set(),
    "python-cleanup": set(),
    "python-lock-order": {"locks"},
    "ros2-callbacks": {"guard_locks", "compile_database"},
    "resource-monitor": {
        "recovery_report",
        "recovery_ms",
        "min_recoveries",
        "detection_ms",
        "restore_ms",
        "inputs",
        "argv",
        "limits",
        "min_seconds",
        "interval_ms",
        "max_sample_gap_ms",
        "growth_limits",
        "drift_limits",
        "min_threads",
        "min_thread_seconds",
        "process_group",
        "min_processes",
        "window_samples",
    },
    "ros2-graph": {"require_peers"},
    "ros2-launch": set(),
    "ros2-parameters": {
        "source",
        "config",
        "node",
        "function",
        "require_usage",
        "required_parameters",
    },
    "stability": {
        "inputs",
        "argv",
        "report",
        "limits",
        "rounds",
        "minimums",
        "ros_topics",
        "ros_flows",
        "ros_states",
        "ros_managed_nodes",
        "plc_links",
        "recovery_ms",
        "min_recoveries",
        "detection_ms",
        "restore_ms",
        "required_checks",
    },
    "ros2-packages": {"paths", "interface_baseline"},
    "js-complexity": {
        "max_params",
        "max_statements",
        "max_lines",
        "max_callbacks",
        "max_depth",
        "complexity",
    },
    "js-duplicates": {"min_lines", "min_tokens", "maximum"},
    "js-coverage": {
        "config",
        "runner",
        "statements",
        "argv",
        "branches",
        "lines",
        "functions",
    },
    "js-types": {"config"},
    "js-dependencies": {"config", "forbidden", "architecture"},
    "js-vulnerabilities": {"severity"},
    "js-mutation": {
        "inputs",
        "runner",
        "argv",
        "mutant_timeout",
        "config",
        "jobs",
        "minimum",
    },
    "frontend-docs": set(),
    "eslint": set(),
    "parameter-docs": {"paths", "documentation"},
    "pyright": {"config"},
    "dependencies": {"forbidden", "include_forbidden", "module_roots"},
    "security": set(),
    "secrets": {"paths", "max_bytes"},
    "vulnerabilities": {"requirements"},
    "crapper": {"inputs", "pytest_args", "threshold"},
    "dryer": {"threshold", "min_lines", "min_nodes"},
    "mutator": {"inputs", "pytest_args", "max_mutants", "mutant_timeout"},
    "doxygen": {"executable"},
    "cpp-build": MULTI_PACKAGE,
    "clang-tidy": MULTI_PACKAGE | {"extra_checks"},
    "cpp-coverage": MULTI_PACKAGE | {"minimum"},
    "cpp-sanitizers": MULTI_PACKAGE | {"kind", "instrumentation_scope"},
    "cpp-thread": MULTI_PACKAGE,
    "cpp-complexity": {"threshold"},
    "cpp-duplicates": {"min_lines", "min_tokens"},
    "cpp-mutation": MULTI_PACKAGE | {"max_mutants", "extended", "equivalent_reviews"},
    "runtime-dependencies": {"inputs", "runner", "scenarios", "architecture"},
    "business-contracts": {"inputs", "argv", "contract"},
    "acceptance": {
        "inputs",
        "argv",
        "report",
        "limits",
        "minimums",
        "ros_topics",
        "ros_flows",
        "ros_states",
        "ros_managed_nodes",
        "plc_links",
        "recovery_ms",
        "min_recoveries",
        "detection_ms",
        "restore_ms",
        "required_checks",
    },
}


def validate_settings(settings):
    """校验高级检查参数，拒绝未知字段、错写模式和非有限阈值。

    Args:
        settings: 按检查器名称索引的高级配置，原地校验但不执行检查。
    """
    from .config import PROFILES

    if not isinstance(settings, dict) or set(settings) - set(REGISTRY):
        raise ValueError("settings 含未知高级检查")
    for name, options in settings.items():
        if not isinstance(options, dict) or set(options) - (COMMON | OPTIONS[name]):
            raise ValueError(f"{name} 含未知设置项")
        if (
            name == "java-http"
            and "nginx" in options
            and (not isinstance(options["nginx"], str) or not options["nginx"].strip())
        ):
            raise ValueError("nginx 需要配置文件路径")
        if (
            name == "java-http"
            and "compose" in options
            and (
                "nginx" not in options
                or not isinstance(options["compose"], str)
                or not options["compose"].strip()
            )
        ):
            raise ValueError("java-http 关联处理器需要 compose 和 nginx 路径")
        if "frontend" in options and (
            not isinstance(options["frontend"], str) or not options["frontend"].strip()
        ):
            raise ValueError("frontend 需要工程内目录")
        if name in {"java-spring", "java-http"} and (
            not isinstance(options.get("contract"), (str, dict))
            or not options["contract"]
        ):
            raise ValueError(f"{name} 需要 contract 服务清单")
        if name == "java-vulnerabilities" and not options.get("public_groups"):
            raise ValueError("须配置 public_groups 指定可公开查询的 Maven 分组")
        if name == "java-messages" and (
            not isinstance(options.get("dto"), str)
            or not options["dto"].endswith(".java")
            or not options.get("inputs")
            or not options.get("argv")
        ):
            raise ValueError("java-messages 需要 dto、inputs 和 argv")
        if name == "java-schema":
            columns = options.get("columns", {})
            if (
                not isinstance(options.get("migrations"), list)
                or not options["migrations"]
                or any(
                    not isinstance(v, str) or not v.strip()
                    for v in [
                        *options["migrations"],
                        options.get("dto"),
                        options.get("table"),
                        options.get("response", "sample"),
                    ]
                )
                or not isinstance(columns, dict)
                or any(
                    not isinstance(v, str) or not v.strip() for v in columns.values()
                )
            ):
                raise ValueError(
                    "java-schema 需要有序 migrations、dto、table 和有效列映射"
                )
        if name == "load-test":
            if (
                not options.get("inputs")
                or not options.get("argv")
                or any(
                    type(options.get(k)) is not int
                    for k in ("workers", "runs", "p95_ms")
                )
                or not 1 <= options["workers"] <= 8
                or not options["workers"] <= options["runs"] <= 100
                or options["p95_ms"] <= 0
            ):
                raise ValueError(
                    "load-test 需要 inputs、argv、1 至 8 个并发副本、最多 100 个样本和正整数 p95_ms"
                )
        if name == "compose-links" and any(
            not isinstance(options.get(key), str) or not options[key].strip()
            for key in ("compose", "nginx", "proxy")
        ):
            raise ValueError("compose-links 需要 compose、nginx 和 proxy")
        if "javadoc" in options and type(options["javadoc"]) is not bool:
            raise ValueError("java-static.javadoc 必须是布尔值")
        if "release" in options and (
            type(options["release"]) is not int or options["release"] < 8
        ):
            raise ValueError(f"{name}.release 必须是至少为 8 的整数")
        if "interface_baseline" in options:
            baseline = options["interface_baseline"]
            if not isinstance(baseline, str) or not baseline.strip():
                raise ValueError("interface_baseline 需要工程内的快照路径")
        if "compile_database" in options and (
            not isinstance(options["compile_database"], str)
            or not options["compile_database"].strip()
        ):
            raise ValueError("compile_database 需要工程内的数据库路径")
        if name == "python-lock-order" or "guard_locks" in options:
            locks = options.get(
                "locks" if name == "python-lock-order" else "guard_locks"
            )
            if (
                not isinstance(locks, list)
                or not locks
                or any(
                    not isinstance(lock, str)
                    or not all(part.isidentifier() for part in lock.split("."))
                    for lock in locks
                )
                or len(set(locks)) != len(locks)
            ):
                raise ValueError("locks 必须为非空且不重复的锁名称列表")
        for field in (
            "growth_limits",
            "drift_limits",
            "recovery_ms",
            "detection_ms",
            "restore_ms",
        ):
            if field in options:
                bounds = options[field]
                if (
                    not isinstance(bounds, dict)
                    or not bounds
                    or any(
                        not isinstance(key, str)
                        or not key.strip()
                        or type(value) not in {int, float}
                        or not math.isfinite(value)
                        or value < 0
                        for key, value in bounds.items()
                    )
                ):
                    raise ValueError(f"{field} 必须为非空的非负有限数值映射")
        for field in ("detection_ms", "restore_ms"):
            if set(options.get(field, {})) - set(options.get("recovery_ms", {})):
                raise ValueError(f"{field} 的场景必须同时配置 recovery_ms")
        if "min_recoveries" in options:
            counts = options["min_recoveries"]
            if (
                not isinstance(counts, dict)
                or not counts
                or set(counts) - set(options.get("recovery_ms", {}))
                or any(type(value) is not int or value < 1 for value in counts.values())
            ):
                raise ValueError("min_recoveries 需要已配置恢复时限的场景和正整数次数")
        if "required_checks" in options:
            required = options["required_checks"]
            if (
                not isinstance(required, list)
                or not required
                or any(not isinstance(key, str) or not key.strip() for key in required)
                or len(required) != len(set(required))
            ):
                raise ValueError("required_checks 必须是不重复的非空判据名称列表")
        if "plc_links" in options:
            links = options["plc_links"]
            if not isinstance(links, dict) or not links:
                raise ValueError("plc_links 需要非空链路配置")
            for link, spec in links.items():
                if (
                    not isinstance(link, str)
                    or not link.strip()
                    or not isinstance(spec, dict)
                    or set(spec) != {"max_reconnect_ms", "min_reconnects"}
                    or any(type(v) is not int or v < 1 for v in spec.values())
                ):
                    raise ValueError(
                        "plc_links 每条链路需要正整数 max_reconnect_ms 和 min_reconnects"
                    )
        if {"ros_topics", "ros_states", "ros_managed_nodes", "ros_flows"}.intersection(
            options
        ):
            from .acceptance import validate_ros

            validate_ros(options)
        if name == "third-party":
            from .vendor_audit import validate as validate_vendor

            validate_vendor(options)
        if name == "config-contracts":
            from .config_contracts import validate

            validate(options)
        if name == "stability" and (
            type(options.get("rounds", 3)) is not int
            or not 2 <= options.get("rounds", 3) <= 1000
        ):
            raise ValueError("stability.rounds 必须为 2 至 1000 的整数")
        if "extended" in options and type(options["extended"]) is not bool:
            raise ValueError("extended 需要布尔值")
        if "equivalent_reviews" in options:
            reviews = options["equivalent_reviews"]
            if not isinstance(reviews, dict) or not reviews:
                raise ValueError("equivalent_reviews 需要非空映射")
            for key, review in reviews.items():
                if (
                    not isinstance(key, str)
                    or not re.fullmatch("[0-9a-f]{64}", key)
                    or not isinstance(review, dict)
                    or set(review) != {"reviewer", "reason"}
                    or any(
                        not isinstance(v, str) or not v.strip() for v in review.values()
                    )
                ):
                    raise ValueError("equivalent_reviews 需要变异摘要、复核人和理由")
        if "extra_checks" in options:
            extra = options["extra_checks"]
            if (
                not isinstance(extra, list)
                or not extra
                or any(
                    not isinstance(rule, str)
                    or not re.fullmatch(r"[a-z][a-z0-9-]*", rule)
                    for rule in extra
                )
                or len(extra) != len(set(extra))
            ):
                raise ValueError("clang-tidy.extra_checks 需要不重复的完整规则名")
        if "instrumentation_scope" in options:
            if (
                options["instrumentation_scope"] != "targets"
                or not options.get("colcon_packages")
                or not options.get("files")
                or options.get("kind", "address,undefined") != "address,undefined"
            ):
                raise ValueError(
                    "instrumentation_scope 仅支持显式提供 colcon_packages 和 files 的 targets 内存检测"
                )
        if "colcon_packages" in options:
            packages = options["colcon_packages"]
            if (
                not isinstance(packages, list)
                or not packages
                or not all(
                    isinstance(package, str)
                    and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", package)
                    for package in packages
                )
                or len(packages) != len(set(packages))
            ):
                raise ValueError("colcon_packages 需要非空且不重复的包名列表")
            if isinstance(options.get("configure_args"), list) and any(
                not isinstance(arg, str) or not arg.startswith("-D")
                for arg in options["configure_args"]
            ):
                raise ValueError("colcon 模式只接受 -D 开头的 CMake 变量")
        if (
            name == "ros2-graph"
            and type(options.get("require_peers", False)) is not bool
        ):
            raise ValueError("ros2-graph.require_peers 必须为布尔值")
        if name == "ros2-parameters":
            if "required_parameters" in options:
                keys = options["required_parameters"]
                if (
                    not isinstance(keys, list)
                    or not keys
                    or any(not isinstance(k, str) or not k.strip() for k in keys)
                    or len(set(keys)) != len(keys)
                ):
                    raise ValueError("required_parameters 需要不重复的非空参数名列表")
            if type(options.get("require_usage", False)) is not bool:
                raise ValueError("ros2-parameters.require_usage 必须为布尔值")
            for key in ("source", "config", "node", "function"):
                value = options.get(
                    key, "declare_parameter" if key == "function" else None
                )
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"ros2-parameters.{key} 需要非空字符串")
        if name == "runtime-dependencies":
            if options.get("runner", "node") not in {"node", "report"}:
                raise ValueError("runtime-dependencies.runner 无效")
            scenarios = options.get("scenarios")
            if (
                not isinstance(scenarios, dict)
                or not scenarios
                or any(
                    not isinstance(key, str)
                    or not key.strip()
                    or not isinstance(value, list)
                    or not value
                    or any(not isinstance(arg, str) or not arg for arg in value)
                    for key, value in scenarios.items()
                )
            ):
                raise ValueError("scenarios 必须为场景标识到非空 argv 的映射")
        if name in {"runtime-dependencies", "business-contracts"}:
            key = "architecture" if name == "runtime-dependencies" else "contract"
            if not isinstance(options.get(key), str) or not options[key].strip():
                raise ValueError(f"{name}.{key} 必须为非空规范路径")
        if name.startswith("js-"):
            for key in (
                "complexity",
                "max_depth",
                "max_params",
                "max_statements",
                "max_lines",
                "max_callbacks",
            ):
                if key in options and (
                    type(options[key]) is not int or options[key] < 1
                ):
                    raise ValueError(f"{name}.{key} 必须是正整数")
            for key in ("maximum", "lines", "branches", "functions", "statements"):
                if key in options and (
                    type(options[key]) not in {int, float}
                    or not math.isfinite(options[key])
                    or not 0 <= options[key] <= 100
                ):
                    raise ValueError(f"{name}.{key} 必须在 0 到 100 之间")
            if "config" in options and (
                not isinstance(options["config"], str) or not options["config"]
            ):
                raise ValueError(f"{name}.config 必须是非空路径")
            runners = {
                "js-coverage": {"c8", "vitest"},
                "js-mutation": {"command", "vitest"},
            }
            if "runner" in options and options["runner"] not in runners.get(
                name, set()
            ):
                raise ValueError(f"{name}.runner 无效")
            if "severity" in options and options["severity"] not in {
                "info",
                "low",
                "moderate",
                "high",
                "critical",
            }:
                raise ValueError("js-vulnerabilities.severity 无效")
        if "architecture" in options and (
            not isinstance(options["architecture"], str) or not options["architecture"]
        ):
            raise ValueError("architecture 必须是工程内非空路径")
        if "documentation" in options:
            documentation = options["documentation"]
            if not isinstance(documentation, dict) or not all(
                isinstance(key, str) and key and isinstance(value, str) and value
                for key, value in documentation.items()
            ):
                raise ValueError(
                    "documentation必须为配置路径到Markdown路径的非空字符串映射"
                )
        if options.get("profile", "full") not in PROFILES:
            raise ValueError(f"{name} profile 无效")
        for key in (
            "timeout",
            "threshold",
            "minimum",
            "min_lines",
            "min_nodes",
            "min_tokens",
            "max_mutants",
            "mutant_timeout",
            "jobs",
            "max_bytes",
        ):
            if key not in options:
                continue
            value = options[key]
            if (
                type(value) not in {int, float}
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name}.{key} 必须为有限正数")
        for key in (
            "jobs",
            "max_mutants",
            "min_lines",
            "min_nodes",
            "min_tokens",
            "max_bytes",
        ):
            if key in options and type(options[key]) is not int:
                raise ValueError(f"{name}.{key} 必须为整数")
        if name == "dryer" and options.get("threshold", 0.8) > 1:
            raise ValueError("dryer.threshold 不得超过1")
        if options.get("minimum", 80) > 100:
            raise ValueError("覆盖率门槛不得超过100")
        for key in (
            "files",
            "inputs",
            "pytest_args",
            "paths",
            "configure_args",
            "argv",
            "module_roots",
            "public_groups",
        ):
            if key in options and (
                not isinstance(options[key], list)
                or any(not isinstance(v, str) or not v for v in options[key])
            ):
                raise ValueError(f"{name}.{key} 必须为字符串数组")
        for key in ("forbidden", "include_forbidden"):
            if key in options and (
                not isinstance(options[key], list)
                or any(
                    not isinstance(r, dict)
                    or set(r) != {"from", "to"}
                    or any(not isinstance(v, str) or not v for v in r.values())
                    for r in options[key]
                )
            ):
                raise ValueError(f"{name}.{key} 规则必须包含 from/to 非空字符串")
        if "limits" in options and (
            not isinstance(options["limits"], dict)
            or any(
                type(v) not in {int, float} or not math.isfinite(v)
                for v in options["limits"].values()
            )
        ):
            raise ValueError("limits 必须为有限数值映射")
        if "minimums" in options:
            lower = options["minimums"]
            upper = options.get("limits", {})
            if (
                not isinstance(lower, dict)
                or not lower
                or any(
                    not isinstance(key, str)
                    or not key.strip()
                    or type(value) not in {int, float}
                    or not math.isfinite(value)
                    or (key in upper and value > upper[key])
                    for key, value in lower.items()
                )
            ):
                raise ValueError("minimums 需要非空有限数值映射且下限不能超过上限")
        if name == "resource-monitor":
            from .resources import METRICS

            if ("recovery_report" in options) != ("recovery_ms" in options):
                raise ValueError("recovery_report 和 recovery_ms 必须同时配置")
            if "recovery_report" in options:
                from pathlib import Path

                report = options["recovery_report"]
                if (
                    not isinstance(report, str)
                    or not report.strip()
                    or Path(report).is_absolute()
                    or ".." in Path(report).parts
                ):
                    raise ValueError("recovery_report 需要副本内相对路径")
            group = options.get("process_group", False)
            minimum_processes = options.get("min_processes", 1)
            if (
                type(group) is not bool
                or type(minimum_processes) is not int
                or minimum_processes < 1
                or ("min_processes" in options and not group)
            ):
                raise ValueError(
                    "process_group 必须为布尔值，min_processes 仅在进程组模式下接受正整数"
                )
            metrics = METRICS | ({"processes"} if group else set())
            limits = options.get("limits", {})
            interval = options.get("interval_ms", 500)
            minimum = options.get("min_seconds")
            if (
                not limits
                or set(limits) - metrics
                or any(value < 0 for value in limits.values())
            ):
                raise ValueError("resource-monitor.limits 需要非负的资源指标上限")
            if type(interval) is not int or interval < 10:
                raise ValueError("interval_ms 必须是至少 10 的整数")
            if (
                type(minimum) not in {int, float}
                or not math.isfinite(minimum)
                or not 0 < minimum < options.get("timeout", 300)
                or 2 * interval >= 1000 * options.get("timeout", 300)
            ):
                raise ValueError(
                    "min_seconds 必须为正数，超时需覆盖最短时长和两个采样周期"
                )
            if "max_sample_gap_ms" in options:
                gap = options["max_sample_gap_ms"]
                if type(gap) is not int or gap <= interval:
                    raise ValueError("max_sample_gap_ms 必须为大于采样周期的整数")
            if "min_threads" in options or "min_thread_seconds" in options:
                threads = options.get("min_threads")
                duration = options.get("min_thread_seconds")
                if (
                    group
                    or type(threads) is not int
                    or threads < 2
                    or type(duration) not in {int, float}
                    or not math.isfinite(duration)
                    or not 0 < duration < options.get("timeout", 300)
                    or "max_sample_gap_ms" not in options
                ):
                    raise ValueError(
                        "多线程观测仅支持主进程，需要 min_threads 至少为 2、有效 min_thread_seconds 和 max_sample_gap_ms"
                    )
            growth = options.get("growth_limits", {}) | options.get("drift_limits", {})
            window = options.get("window_samples", 5)
            if (
                set(growth) - (metrics - {"cpu_percent"})
                or ("window_samples" in options and not growth)
                or type(window) is not int
                or not 3 <= window <= 10000
                or (
                    growth
                    and 3 * window * interval >= options.get("timeout", 300) * 1000
                )
            ):
                raise ValueError(
                    "增长检查需要内存、线程或描述符上限，窗口为 3 至 10000 次采样，超时需覆盖三个窗口"
                )
            if not options.get("inputs") or not options.get("argv"):
                raise ValueError("resource-monitor 需要提供 inputs 和 argv")


def advanced_checks(root, cfg, files, output, profile, enabled):
    """按配置执行高级适配器，保留每项原始证据和明确失败状态。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        cfg: 已完成边界校验的工程配置映射。
        files: 本次扫描得到的相对源码路径到语言的映射。
        output: 本次检查的独立输出目录，调用前应已创建。
        profile: 本次检查模式：quick、full 或 deep。
        enabled: 是否允许执行项目命令或需要授权的高级检查。
    """
    from .config import profile_selected

    from .tasks import MissingTool

    results = []
    for name in cfg["checks"]:
        if name not in REGISTRY:
            continue
        start = time.monotonic()
        module, function, language, default, executes = REGISTRY[name]
        options = dict(cfg.get("settings", {}).get(name, {}))
        selected = profile_selected(options.get("profile", default), profile)
        if not selected:
            result = dict(status="not-run", reason="不属于本次模式")
        elif language and language not in files.values():
            result = dict(status="not-applicable", reason="范围内无适用语言源码")
        elif (
            executes
            or options.get("executable")
            or options.get("compile_database")
            or (name == "parameter-docs" and "javascript" in files.values())
        ) and not enabled:
            result = dict(
                status="not-run",
                reason="需 --run-commands 执行自定义程序、隔离测试/构建或漏洞查询",
            )
        else:
            folder = output / name
            folder.mkdir()
            if name == "cpp-thread":
                options["kind"] = "thread"
            try:
                callback = getattr(
                    importlib.import_module("code_supervisor." + module), function
                )
                result = callback(root, files, options, folder)
            except Exception as exc:
                result = dict(status="error", reason=f"{type(exc).__name__}: {exc}")
                if isinstance(exc, (MissingTool, ModuleNotFoundError)):
                    result["missing_tool"] = str(exc)
        if result["status"] not in {"not-run", "not-applicable"}:
            result["seconds"] = round(time.monotonic() - start, 4)
        results.append(
            dict(result, id=name, selected=selected, configured_options=options)
        )
    return results
