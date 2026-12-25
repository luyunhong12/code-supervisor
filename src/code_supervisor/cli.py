"""统一命令行入口，保存检查证据并明确未完成的范围。"""

import argparse
from datetime import datetime, timezone
import hashlib
import html
import os
import time
import json
from pathlib import Path
import subprocess
import sys
import uuid

from .dashboard import module_plan, overview
from .detect import java_template, preparation_scripts
from . import __version__, RULE_SET_VERSION
from .onboarding import (
    scaffold_frontend,
    detect_language,
    frontend_template,
    frontend_doctor,
    setup_frontend,
    toolchain_identity,
)
from .inventory import (
    project_inventory,
    completeness,
    reconcile_results,
    summary_lines,
    capability_catalog,
)
from .exceptions import apply_exceptions
from .adapters import REGISTRY, advanced_checks
from .checks import black_check, python_docs, ruff_check
from .config import PROFILE_ORDER, profile_selected, discover, load, inside, walk
from .cpp import cpp_docs
from .tasks import snapshot, CheckError
from .process import execute, junit_result, record_test_summary
from .reporting import (
    compare_reports,
    doctor,
    sarif,
    risk_list,
    diagnostic_rows,
    diagnostic_summary,
    EXTERNAL_CATEGORIES,
    project_risk,
    risk_overview,
    repair_review,
    repair_text,
)

TEMPLATE = """version = 1
name = "my-project"
source = ["."]
exclude = []
checks = ["python-docs", "black", "ruff", "cpp-docs", "parameter-docs"]
policy = []

# 填入相关配置目录；空列表仅检查 Python/C++ 函数参数。
[settings.parameter-docs]
paths = []

[required]
full = ["tests"]
deep = ["tests"]

# 配置好实际命令后取消注释。只执行可信配置。
# [[commands]]
# id = "tests"
# argv = ["{python}", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
# profile = "full"
# timeout = 120
# finding_codes = [1]
"""
LABELS = {
    "pass": "通过",
    "fail": "发现问题",
    "error": "执行错误",
    "not-run": "未执行",
    "not-applicable": "不适用",
}


def fingerprints(root, files):
    """返回源码 SHA256；读取失败传播给调用方。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
    """
    return {
        name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in files
    }


def git_metadata(root):
    """读取 Git 提交和工作区状态；非 Git 工程也可正常检查。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
    """
    result = {}
    for key, args in (
        ("head", ["rev-parse", "HEAD"]),
        ("status", ["status", "--porcelain"]),
    ):
        try:
            done = subprocess.run(
                ["git", "-C", str(root), *args],
                capture_output=True,
                text=True,
                timeout=10,
            )
            result[key] = done.stdout.strip() if done.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            result[key] = None
    return result


def builtin_checks(root, cfg, files, output):
    """逐项执行内置检查；不适用或依赖缺失均显式记录。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        cfg: 已完成边界校验的工程配置映射。
        files: 本次扫描得到的相对源码路径到语言的映射。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    results = []
    for name in cfg["checks"]:
        if name in REGISTRY:
            continue
        start = time.monotonic()
        language = "cpp" if name == "cpp-docs" else "python"
        selected = [f for f, lang in files.items() if lang == language]
        if not selected:
            result = {
                "status": "not-applicable",
                "reason": f"范围内没有 {language} 文件",
            }
        else:
            try:
                if name == "ruff":
                    result = ruff_check(root, selected, output)
                else:
                    callback = {
                        "black": black_check,
                        "python-docs": python_docs,
                        "cpp-docs": cpp_docs,
                    }[name]
                    result = callback(root, selected)
            except Exception as exc:
                result = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}
                if isinstance(exc, ModuleNotFoundError):
                    result["missing_tool"] = str(exc)
            result["seconds"] = round(time.monotonic() - start, 4)
        results.append(dict(result, id=name, files=selected))
    return results


def run_build(root, item, output):
    """按准备、构建、成品检查顺序执行，任一阶段失败即停止。

    Args:
        root: 工程根目录。
        item: 已校验的命令配置。
        output: 运行证据目录。
    """
    name = item["id"]
    junit = output / (name + ".junit.xml")
    collect = any("{junit}" in arg for arg in item["argv"])
    if collect and (junit.exists() or junit.is_symlink()):
        return dict(status="error", reason="拒绝复用已有 JUnit 文件")
    work = inside(root, item["cwd"]) if "cwd" in item else root
    if "inputs" in item:
        directory = output / (name + ".build")
        directory.mkdir()
        work = snapshot(root, directory, item)
    stages = []
    result = {}
    for stage in ("prepare", "argv", "verify"):
        if stage not in item:
            continue
        if stage == "argv":
            if source := item.get("java_source"):
                folder = inside(work, source)
                if not folder.is_dir() or not any(
                    path.suffix == ".java" for path in walk(folder)
                ):
                    scripts = preparation_scripts(root, source)
                    return dict(
                        status="error",
                        stages=stages,
                        reason=f"构建前置源码缺失 {source}，需先完成下载、校验或生成。候选脚本 "
                        + ("、".join(scripts) or "未识别"),
                        preparation_scripts=scripts,
                    )
            if collect and (junit.exists() or junit.is_symlink()):
                return dict(
                    status="error", stages=stages, reason="准备阶段不得提供构建测试报告"
                )
            if "artifact" in item:
                artifact = work / item["artifact"]
                inside(work, item["artifact"])
                if artifact.exists() or artifact.is_symlink():
                    return dict(
                        status="error", stages=stages, reason="拒绝复用已有构建产物"
                    )
        log = name if stage == "argv" else name + "." + stage
        args = [
            (
                str(output / (name + ".cache"))
                if arg == "{gradle_cache}"
                else arg.replace("{junit}", str(junit))
            )
            for arg in item[stage]
        ]
        row = execute(
            args,
            work,
            output / (log + ".log"),
            item["timeout"],
            item["finding_codes"] if stage == "argv" else (),
        )
        if stage == "argv":
            result = row
            if collect:
                junit_result(junit, result)
            if "test_format" in item:
                record_test_summary(result, item["test_format"])
        stages.append(dict(row, stage=stage))
        if row["status"] != "pass":
            return dict(row, stages=stages) if "inputs" in item else row
        if stage in {"argv", "verify"} and "artifact" in item:
            path = work / item["artifact"]
            if (
                path.is_symlink()
                or not inside(work, item["artifact"]).is_file()
                or not path.stat().st_size
            ):
                return dict(status="error", stages=stages, reason="未生成非空构建产物")
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if stage == "verify" and digest != result["artifact_sha256"]:
                return dict(
                    status="error", stages=stages, reason="验包期间产物内容发生变化"
                )
            result["artifact_sha256"] = digest
    if "inputs" in item:
        result["stages"] = stages
        result["seconds"] = sum(row.get("seconds", 0) for row in stages)
    return result


def command_checks(root, cfg, profile, enabled, output):
    """按模式运行显式配置命令，未授权执行时仅记录未执行。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        cfg: 已完成边界校验的工程配置映射。
        profile: 本次检查模式：quick、full 或 deep。
        enabled: 是否允许执行项目命令或需要授权的高级检查。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    results = []
    for item in cfg["commands"]:
        selected = profile_selected(item.get("profile", "full"), profile)
        if not selected or not enabled:
            result = {
                "status": "not-run",
                "reason": (
                    "不属于本次模式"
                    if not selected
                    else "配置命令需要 --run-commands 才会执行"
                ),
            }
        else:
            try:
                result = run_build(root, item, output)
            except (CheckError, OSError, ValueError) as exc:
                result = dict(status="error", reason=str(exc))
        results.append(dict(result, id=item["id"], selected=selected))
    return results


def outcome(results):
    """计算本次门禁退出码：0 已执行范围通过、1 问题、2 错误/不完整。

    Args:
        results: 已执行和未执行检查的结果记录列表。
    """
    selected = [r for r in results if r.get("selected", True)]
    if any(r["status"] in {"error", "not-run"} for r in selected):
        return 2
    return (
        1 if any(r.get("gate_status", r["status"]) == "fail" for r in selected) else 0
    )


def write_report(output, report):
    """保存 JSON 与中文文本报告，不向终端输出配置命令的原始日志。

    Args:
        output: 本次检查的独立输出目录，调用前应已创建。
        report: 包含检查结果、范围和运行元信息的报告映射。
    """
    summary = report["diagnostic_summary"] = diagnostic_summary(report)
    report["risks"] = risk_list(report)
    report["project_risk"] = project_risk(report)
    (output / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output / "report.sarif").write_text(
        json.dumps(sarif(report), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "代码督导队检查报告",
        f"项目：{report['root']}",
        f"模式：{report['profile']}；文件数：{len(report['files'])}；退出码：{report['exit_code']}",
        "通过仅指本次已执行的规则子集，不是完整 Google/Doxygen 或业务正确性认证。",
        "",
    ]
    kinds = summary["project_by_kind"]
    lines.extend(
        [
            f"项目问题 {summary['project_total']} 条（含未归类诊断），功能与质量 {kinds.get('functional',0)} 条，排版格式 {kinds.get('formatting',0)} 条，文档规范 {kinds.get('documentation',0)} 条，配置警告 {kinds.get('configuration',0)} 条",
            f"第三方、压缩和生成代码另计 {summary['external_total']} 条，所有诊断保留原门禁判定。",
            f"全量原始诊断 {summary['raw']} 条，跨检查合并 {summary['duplicates']} 条，全量去重 {summary['unique']} 条",
        ]
    )
    categories = report.get("inventory", {}).get("source_categories", {})
    for key, label in (
        ("project", "项目源码"),
        ("third_party", "第三方源码"),
        ("minified", "压缩文件"),
        ("generated", "生成文件"),
    ):
        lines.append(
            f"{label} {list(categories.values()).count(key)} 个文件，{summary['by_category'].get(key, 0)} 条独立诊断"
        )
    lines.extend(risk_overview(report))
    if "completeness" in report:
        lines.extend(summary_lines(report))
        for item in report["completeness"]["manual_review"]:
            lines.append(
                f"人工核对 {item.get('file')}:{item.get('line')} {item['reason']}"
            )
        for name in report["inventory"]["outside_source"]:
            lines.append("源码范围外 " + name)
    if report["risks"]:
        lines.append(
            "风险处理顺序（P0 补齐证据，P1 优先排查，P2 常规修复，P3 人工复核）"
        )
        previous = None
        for risk in report["risks"]:
            section = (
                "第三方、压缩及生成代码附录"
                if risk.get("category") in EXTERNAL_CATEGORIES
                else (
                    "排版格式、文档规范与配置警告"
                    if risk.get("kind")
                    in {"documentation", "configuration", "formatting"}
                    else "检查执行、功能风险与人工复核"
                )
            )
            if previous != section:
                lines.append(section)
                previous = section
            location = f"{risk['file']}:{risk['line']}" if risk.get("file") else ""
            lines.append(
                f"  {risk['priority']} {','.join(risk.get('sources', [risk['check']]))} {location} [{risk['rule']}] {risk['message']}"
            )
    (output / "risk-summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for result in diagnostic_rows(report):
        lines.append(f"{result['id']}：{LABELS[result['status']]}")
        for entry in result.get("alternate_routes", []):
            lines.append(
                f"  入口待确认 {entry['file']}:{entry['line']} {entry['verb']} {entry['path']} 经 {entry['via']} {entry['source']}:{entry['source_line']}"
            )
            if entry.get("handler_file"):
                lines.append(
                    f"    静态处理分支 {entry['service']} {entry['forwarded']} {entry['handler_file']}:{entry['handler_line']}"
                )
        for link in result.get("client_guards", []):
            lines.append(
                f"  Feign {link['client']}:{link['line']} → {link['controller']}:{link['controller_line']} 权限声明或内部检查 {link['guard']}"
            )
        for phase in result.get("stages", []):
            lines.append(
                f"  {phase['stage']} {phase['status']} 证据 {phase.get('log', '')}"
            )
        if result.get("artifact_sha256"):
            lines.append(f"  产物 SHA-256 {result['artifact_sha256']}")
        if "seconds" in result:
            lines.append(f"  耗时 {result['seconds']} 秒")
        if "tests" in result:
            lines.append(f"  测试数 {result['tests']}")
        if "tests_skipped" in result:
            lines.append(
                f"  跳过 {result['tests_skipped']}，失败 {result['tests_failed']}"
            )
        if "sampled_seconds" in result:
            label = "进程组" if result.get("process_group") else "主进程"
            lines.append(
                f"  {label}采样 {result['samples']} 次，观测 {result['sampled_seconds']:.3f} 秒"
            )
            for metric, peak in result["peaks"].items():
                lines.append(f"  {metric} 峰值 {peak:.3f}")
            if "thread_span_seconds" in result:
                lines.append(
                    f"  连续线程达标跨度 {result['thread_span_seconds']:.3f} 秒"
                )
            for metric, detail in result.get("growth", {}).items():
                if "drift" in detail:
                    lines.append(f"  {metric} 首尾窗口增量 {detail['drift']:.3f}")
                lines.append(f"  {metric} 最大持续增量 {detail['increase']:.3f}")
        for scenario, delay in result.get("recovery_ms", {}).items():
            lines.append(f"  {scenario} 最慢恢复 {delay} 毫秒")
        if result.get("coverage_details"):
            details = result["coverage_details"]
            if result.get("branch_plan"):
                lines.append(f"  分支补测建议 {result['branch_plan']}")
                for entry in result.get("branch_examples", []):
                    lines.append(
                        f"  {entry['file']}:{entry['line']} 缺 {entry['missing']} 个分支，{entry['action']}"
                    )
            if result.get("coverage_page"):
                lines.append(f"  逐行覆盖率 {result['coverage_page']}")
            lines.append(f"  行覆盖率 {result['coverage']:.2f}%")
            for package, rate in result.get("package_coverage", {}).items():
                lines.append(f"  {package} 行覆盖率 {rate:.2f}%")
            for key, label in (("branches", "分支"), ("functions", "函数")):
                value = details[key]
                lines.append(
                    f"  {label}覆盖率 " + ("未知" if value is None else f"{value:.2f}%")
                )
            for gap in details.get("uncovered_branch_lines", []):
                lines.append(
                    f"  {gap['file']}:{gap['line']} 未命中 {gap['missed']} 个分支"
                )
            for line in details["uncovered_lines"]:
                lines.append(f"  未覆盖 {line['file']}:{line['line']}")
        if result.get("gate_status"):
            lines.append("  门禁例外已接受；原始失败诊断保留。")
        for key in ("reason", "scope"):
            if result.get(key):
                lines.append("  " + result[key])
        for issue in result.get("findings", []):
            lines.append(
                f"  {issue['file']}:{issue['line']} [{issue['rule']}] {issue['message']}"
            )
            for call in issue.get("call_chain", []):
                lines.append(f"    → {call['file']}:{call['line']} {call['target']}")
        if result.get("unparsed_files"):
            lines.append("  无法完整解析：" + ", ".join(result["unparsed_files"]))
    lines += [
        "",
        "人工审查：参数单位、契约真实性、架构职责、物理判据仍须人工/AI结合证据审查。",
        "高级检查以各项实际状态与证据为准；未执行的模式不计为通过。",
    ]
    page = overview(report)
    (output / "report.html").write_text(
        page + html.escape("\n".join(lines)) + "</pre></html>", encoding="utf-8"
    )
    (output / "report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def check(args):
    """执行一次检查并保存唯一报告；源码中途变化使本次证据失效。

    Args:
        args: 命令行解析结果，包含工程、配置、输出目录与执行模式。
    """
    root = args.project.resolve()
    if not root.is_dir():
        raise ValueError("项目目录不存在")
    config = args.config.resolve() if args.config else root / "supervisor.toml"
    output_base = (
        args.output.resolve() if args.output else root / ".generated" / "supervisor"
    )
    output = output_base / (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + uuid.uuid4().hex[:8]
    )
    generated = (
        getattr(args, "auto", False)
        and not args.config
        and not config.exists()
        and not config.is_symlink()
    )
    if generated:
        from .detect import draft

        template = draft(root)
        output.mkdir(parents=True, exist_ok=False)
        config = output / "auto-supervisor.toml"
        config.write_text(template, encoding="utf-8")
        print(f"本轮自动配置保存在 {config}，请核对源码范围、建议项和未执行检查。")
    cfg = load(root, config)
    if (
        getattr(args, "resume_mutator", None)
        or getattr(args, "mutation_batch_size", None) is not None
    ):
        if (
            "mutator" not in cfg["checks"]
            or args.profile != "deep"
            or not args.run_commands
        ):
            raise ValueError(
                "变异分批和续跑要求启用 mutator 并指定 --profile deep --run-commands"
            )
        if args.mutation_batch_size is not None and args.mutation_batch_size < 1:
            raise ValueError("变异批次大小必须为正整数")
        options = cfg["settings"].setdefault("mutator", {})
        options["_batch_size"] = args.mutation_batch_size
        options["_resume"] = (
            str(args.resume_mutator.resolve()) if args.resume_mutator else None
        )
    files = discover(root, cfg)
    if not files and "ros2-packages" in cfg["checks"]:

        if not any(item.name == "package.xml" for item in walk(root)):
            raise ValueError("未找到 ROS 包清单")
        if not profile_selected(
            cfg["settings"].get("ros2-packages", {}).get("profile", "full"),
            args.profile,
        ):
            raise ValueError("纯接口工程需要运行包含 ros2-packages 的模式")
    elif not files:
        from .parameter_docs import config_files

        options = cfg.get("settings", {}).get("parameter-docs", {})
        if "parameter-docs" not in cfg["checks"] or not config_files(
            root, options.get("paths", [])
        ):
            raise ValueError(
                "扫描范围内没有 Python/C++/Java/JavaScript/Vue/TypeScript 或已配置的参数文件，拒绝空扫描通过"
            )
    if not generated:
        output.mkdir(parents=True, exist_ok=False)
    inventory = project_inventory(root, cfg, files, output)
    before = {name: inventory["input_hashes"][name] for name in files}
    report = dict(
        version=__version__,
        rule_set_version=RULE_SET_VERSION,
        toolchain=toolchain_identity(root),
        root=str(root),
        profile=args.profile,
        git=git_metadata(root),
        files=files,
        hashes=before,
        inventory=inventory,
        config=str(config),
        auto_generated=generated,
        config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(),
        policy_hashes=fingerprints(root, cfg["policy"]),
    )
    results = builtin_checks(root, cfg, files, output)
    results.extend(command_checks(root, cfg, args.profile, args.run_commands, output))
    results.extend(
        advanced_checks(root, cfg, files, output, args.profile, args.run_commands)
    )
    reconcile_results(cfg, results)
    for row in results:
        if row["id"] == "third-party" and row["status"] == "pass":
            categories = inventory["source_categories"]
            for path in row["vendor_sources"]:
                if categories.get(path) == "project":
                    categories[path] = "third_party"
    required = set(cfg["required"].get(args.profile, []))
    if args.profile in {"stability", "release"}:
        required.update(cfg["required"].get("full", []))
        required.add("stability")
    if args.profile == "release":
        for names in cfg["required"].values():
            required.update(names)
        if not cfg["required"].get("release"):
            results.append(
                dict(
                    id="release-policy",
                    status="error",
                    reason="发布检查需显式声明 required.release",
                )
            )
    for name in sorted(required):
        match = next((r for r in results if r["id"] == name), None)
        if match is None:
            results.append(
                dict(
                    id=name,
                    status="not-run",
                    reason=(
                        "未识别 Maven 或 Gradle 入口，请配置 java-build 编译命令"
                        if name == "java-build"
                        else "本模式要求该检查，但尚未配置适配命令"
                    ),
                )
            )
        elif match["status"] in {"not-run", "not-applicable"}:
            match["selected"] = True
            if match["status"] == "not-applicable":
                match.update(
                    status="error",
                    reason="本模式要求该检查完成，但当前扫描范围不适用",
                )
    try:
        changed = discover(root, cfg) != files
        changed |= (
            hashlib.sha256(config.read_bytes()).hexdigest() != report["config_sha256"]
        )
        changed |= fingerprints(root, cfg["policy"]) != report["policy_hashes"]
        current = project_inventory(root, cfg, files, output)["input_hashes"]
        original = report["inventory"]["input_hashes"]
        report["changed_inputs"] = sorted(
            name
            for name in current.keys() | original.keys()
            if current.get(name) != original.get(name)
        )
        changed |= bool(report["changed_inputs"])
        changed |= toolchain_identity(root) != report["toolchain"]
    except OSError:
        changed = True
    if changed:
        results.append(
            dict(
                id="snapshot",
                status="error",
                reason="检查期间源码、配置或规范变化，结果不代表一致快照",
            )
        )
    if getattr(args, "strict_scope", False) and (
        report["inventory"]["outside_source"]
        or any(item["status"] == "not-run" for item in results)
    ):
        results.append(
            dict(
                id="scope",
                status="error",
                reason="存在范围外源码或已配置但未执行的检查",
            )
        )
    apply_exceptions(
        results, root / cfg["exceptions"] if cfg.get("exceptions") else None
    )
    report.update(
        results=results, exit_code=outcome(results), source_unchanged=not changed
    )
    report["completeness"] = completeness(cfg, report)
    report["module_plan"] = module_plan(report)
    print("\n".join(summary_lines(report)))
    write_report(output, report)
    totals = report["diagnostic_summary"]
    print(
        f"项目问题 {totals['project_total']} 条，第三方、压缩和生成代码另计 {totals['external_total']} 条。下列各检查保留合并前诊断。"
    )
    for result in results:
        print(
            f"{result['id']}: {LABELS[result['status']]} ({len(result.get('findings', []))} 条诊断)"
        )
    print(f"报告：{output / 'report.txt'}")
    return report["exit_code"]


def main():
    """在命令执行期间优先使用仓库内经校验安装的工具。"""
    base = Path(__file__).resolve().parents[2] / ".tools/runtimes"
    paths = [
        str(base / name / "bin")
        for name in ("maven-3.9.9", "node-26.14.0")
        if (base / name / "bin").is_dir()
    ]
    if not paths:
        return dispatch()
    previous = os.environ.get("PATH")
    os.environ["PATH"] = os.pathsep.join(
        [*paths, previous if previous is not None else os.defpath]
    )
    try:
        return dispatch()
    finally:
        if previous is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = previous


def dispatch():
    """解析命令并返回退出码，配置错误给出简短说明。"""
    parser = argparse.ArgumentParser(
        description="代码督导队：无 AI 自动检查＋Markdown 审查流程"
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="action", required=True)
    catalog = sub.add_parser(
        "capabilities", help="列出内置检查、默认模式、命令授权条件和设置项"
    )
    catalog.add_argument("--json", action="store_true", help="输出机器可读清单")
    environment = sub.add_parser("doctor", help="检查工具安装情况")
    environment.add_argument(
        "--language",
        choices=(
            "python",
            "cpp",
            "java",
            "all",
            "javascript",
            "typescript",
            "vue",
            "react",
            "frontend",
        ),
        default="all",
    )
    environment.add_argument(
        "--verify", action="store_true", help="执行 Python/C++ 外部工具版本探针"
    )
    environment.add_argument("--project", type=Path)
    setup = sub.add_parser("setup", help="输出前端依赖安装计划；--install 才执行")
    setup.add_argument("project", type=Path)
    setup.add_argument(
        "--language",
        choices=("javascript", "typescript", "vue", "react", "frontend"),
        default="javascript",
    )
    setup.add_argument("--install", action="store_true")
    vendor = sub.add_parser("vendor-hash", help="只读计算第三方源码树的 SHA-256 摘要")
    vendor.add_argument("folder", type=Path)
    diff = sub.add_parser("compare", help="比较两份历史报告，不隐藏已有问题")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    diff.add_argument(
        "--acceptance-report",
        type=Path,
        help="将修复验收摘要写入新文件，不覆盖已有记录",
    )
    diff.add_argument(
        "--fail-on-new",
        action="store_true",
        help="新增问题返回 1；范围不可比或证据不完整返回 2",
    )
    init = sub.add_parser("init", help="创建项目配置，不覆盖已有文件")
    init.add_argument("project", type=Path, nargs="?", default=Path("."))
    init.add_argument(
        "--detect", action="store_true", help="扫描项目并生成可审阅的检查配置"
    )
    init.add_argument(
        "--language",
        choices=(
            "auto",
            "python",
            "cpp",
            "java",
            "all",
            "javascript",
            "typescript",
            "vue",
            "react",
        ),
        default="auto",
    )
    run = sub.add_parser("check", help="检查源码并输出证据")
    run.add_argument("project", type=Path)
    run.add_argument(
        "--strict-scope",
        action="store_true",
        help="存在范围外源码或配置检查未执行时返回 2",
    )
    run.add_argument("--config", type=Path)
    run.add_argument("--output", type=Path)
    run.add_argument(
        "--mutation-batch-size",
        type=int,
        help="本批最多新执行的 Python 变异数，未完成时返回 2",
    )
    run.add_argument(
        "--resume-mutator", type=Path, help="仅使用可信的本机上次 mutator 证据目录续跑"
    )
    run.add_argument(
        "--auto",
        action="store_true",
        help="无项目配置时在报告目录生成草稿，不覆盖现有配置",
    )
    modes = run.add_mutually_exclusive_group()
    modes.add_argument("--profile", choices=tuple(PROFILE_ORDER), default="quick")
    modes.add_argument(
        "--deep",
        dest="profile",
        action="store_const",
        const="deep",
        help="等同 --profile deep，不隐含命令执行授权",
    )
    run.add_argument(
        "--run-commands",
        action="store_true",
        help="执行可信配置中的命令（测试/构建可能写生成物）",
    )
    args = parser.parse_args()
    try:
        if args.action == "capabilities":
            entries = capability_catalog()
            if args.json:
                print(json.dumps(entries, ensure_ascii=False, indent=2))
            else:
                print(
                    f"共 {len(entries)} 项注册检查，实际启用与执行情况请核对项目报告。"
                )
                print("检查  语言筛选  默认模式  --run-commands  可配置字段")
                for item in entries:
                    gate = {
                        "required": "需要",
                        "conditional": "按条件",
                        "none": "无需",
                    }[item["command_gate"]]
                    if item["command_conditions"]:
                        gate += "(" + ", ".join(item["command_conditions"]) + ")"
                    print(
                        item["id"],
                        item["language"] or "按项目",
                        item["default_profile"],
                        gate,
                        ", ".join(item["settings"]),
                        sep="  ",
                    )
            return 0
        if args.action == "vendor-hash":
            from .vendor_audit import digest

            print(json.dumps(digest(args.folder)))
            return 0
        if args.action == "setup":
            return setup_frontend(args.project.resolve(), args.language, args.install)
        if args.action == "doctor":
            if args.language in {
                "javascript",
                "typescript",
                "vue",
                "react",
                "frontend",
            }:
                return frontend_doctor(
                    (args.project or Path.cwd()).resolve(), args.language
                )
            if args.language == "java" and args.project:
                return doctor(
                    "java", verify=args.verify, project=args.project.resolve()
                )
            return (
                doctor(args.language, verify=True)
                if args.verify
                else doctor(args.language)
            )
        if args.action == "compare":
            before = json.loads(args.before.read_text())
            after = json.loads(args.after.read_text())
            comparison = compare_reports(before, after)
            comparison["acceptance"] = repair_review(before, after, comparison)
            if args.acceptance_report:
                summary = repair_text(before, after, comparison)
                with args.acceptance_report.open("x", encoding="utf-8") as stream:
                    stream.write(summary)
            print(json.dumps(comparison, ensure_ascii=False, indent=2))
            if args.fail_on_new:
                if (
                    not comparison["snapshots_valid"]
                    or comparison["scope_changed"]
                    or comparison["unverified"]
                    or after.get("exit_code") == 2
                ):
                    return 2
                return 1 if comparison["added"] else 0
            return 0
        if args.action == "init":
            if not args.project.is_dir():
                raise ValueError("项目目录不存在")
            if args.detect:
                from .detect import draft

                if args.language != "auto":
                    raise ValueError("--detect 与显式 --language 不能同时使用")
                text = draft(args.project)
                with (args.project / "supervisor.toml").open(
                    "x", encoding="utf-8"
                ) as stream:
                    stream.write(text)
                print(text)
                return 0
            with (args.project / "supervisor.toml").open(
                "x", encoding="utf-8"
            ) as stream:
                language = (
                    detect_language(args.project)
                    if args.language == "auto"
                    else args.language
                )
                frontend = language in {"javascript", "typescript", "vue", "react"}
                if frontend:
                    stream.write(frontend_template(args.project, language))
                elif language == "java":
                    stream.write(java_template(args.project))
                else:
                    stream.write(TEMPLATE)
            if frontend:
                scaffold_frontend(args.project, language)
            print("已创建 supervisor.toml，请确认扫描范围及测试命令。")
            return 0
        return check(args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        print(f"配置或执行错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
