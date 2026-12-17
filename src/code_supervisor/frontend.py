"""通过工程本地 ESLint 检查前端源码，保存逐文件诊断及执行证据。"""

import json
from collections import defaultdict
from pathlib import Path

from .checks import finding
from .process import execute

TOOL_ROOT = Path(__file__).resolve().parents[2]
ESLINT_CONFIGS = ("eslint.config.js", "eslint.config.cjs", "eslint.config.mjs")


def lint_rule(message, fallback):
    """区分 ESLint 自身的配置提示与解析器失败，保留命名规则。

    Args:
        message: ESLint 返回的单个诊断对象。
        fallback: 当前适配器的缺省解析错误标识。
    """
    if message.get("ruleId"):
        return message["ruleId"]
    if not message.get("fatal") and (
        message.get("severity") == 1 or "noInlineConfig" in message["message"]
    ):
        return "ESLINT-CONFIG-WARNING"
    return fallback


def frontend_roots(root, files, docs):
    """按文件就近选择完整依赖，独立文档规则允许复用工具安装。

    Args:
        root: 工程根目录。
        files: 前端相对路径。
        docs: 是否运行独立的文档规则。
    """
    groups = defaultdict(list)
    has_packages = any(
        (root / parent / "package.json").is_file()
        for name in files
        for parent in Path(name).parents
    )
    for name in files:
        choices = [root / parent for parent in Path(name).parents]
        if docs and has_packages:
            choices.append(TOOL_ROOT)
        packages = ["eslint/bin/eslint.js"]
        if docs:
            packages += [
                "eslint-plugin-jsdoc/package.json",
                "comment-parser/package.json",
                "espree/package.json",
            ]
            if name.endswith(".vue"):
                packages += [
                    "vue-eslint-parser/package.json",
                    "@vue/compiler-sfc/package.json",
                ]
            if name.endswith((".ts", ".tsx", ".cts", ".mts")):
                packages.append("typescript/package.json")
        location = next(
            (
                directory
                for directory in choices
                if all(
                    (directory / "node_modules" / package).is_file()
                    for package in packages
                )
            ),
            root,
        )
        if not docs:
            location = next(
                (
                    directory
                    for directory in choices
                    if any((directory / config).is_file() for config in ESLINT_CONFIGS)
                ),
                location,
            )
        groups[location].append(name)
    return groups


def eslint(root, files, options, output):
    """运行项目安装的 ESLint，不下载依赖，不修复源码。

    Args:
        root: 被检查工程的绝对路径。
        files: 扫描范围内的文件和语言映射。
        options: 检查配置，支持超时和显式文件子集。
        output: 已创建的证据目录。
    """
    selected = [name for name, language in files.items() if language == "javascript"]
    if "files" in options:
        requested = options["files"]
        if not requested or set(requested) - set(selected):
            return dict(
                status="error", reason="eslint.files 必须是扫描范围内的非空前端文件子集"
            )
        selected = sorted(set(requested))
    groups = frontend_roots(root, selected, False)
    if not groups:
        return dict(status="not-applicable", reason="范围内无前端文件")
    runs = []
    for index, (directory, names) in enumerate(groups.items()):
        folder = output if len(groups) == 1 else output / f"eslint-{index}"
        folder.mkdir(exist_ok=True)
        runs.append(eslint_group(root, directory, names, options, folder))
    if len(runs) == 1:
        return runs[0]
    return dict(
        status=max(
            (run["status"] for run in runs), key=["pass", "fail", "error"].index
        ),
        files=selected,
        findings=[issue for run in runs for issue in run.get("findings", [])],
        groups=[{k: v for k, v in run.items() if k != "findings"} for run in runs],
        reason="，".join(run["reason"] for run in runs if run.get("reason")),
    )


def eslint_group(root, directory, selected, options, output):
    """运行一套工程配置，逐个核对输出路径。

    Args:
        root: 被检查工程。
        directory: ESLint 所在的工程目录。
        selected: 当前组的源码。
        options: 检查选项。
        output: 本组证据目录。
    """
    candidates = [
        directory,
        *(root / parent for parent in directory.relative_to(root).parents),
    ]
    if any((directory / config).is_file() for config in ESLINT_CONFIGS):
        candidates.append(TOOL_ROOT)
    executable = next(
        (
            base / "node_modules/eslint/bin/eslint.js"
            for base in candidates
            if (base / "node_modules/eslint/bin/eslint.js").is_file()
        ),
        None,
    )
    if not executable:
        return dict(status="error", reason="缺少工程本地 ESLint，请先安装前端开发依赖")
    report = output / "eslint.json"
    result = execute(
        [
            "node",
            str(executable),
            "--no-fix",
            "--no-ignore",
            "--format",
            "json",
            "--output-file",
            str(report),
            "--",
            *[str(root / name) for name in selected],
        ],
        directory,
        output / "eslint.log",
        options.get("timeout", 120),
    )
    if result["status"] == "error":
        return result
    try:
        records = json.loads(report.read_text(encoding="utf-8"))
        if not isinstance(records, list):
            raise ValueError("ESLint 报告必须是数组")
        seen = set()
        issues = []
        for record in records:
            name = Path(record["filePath"]).resolve().relative_to(root).as_posix()
            if name not in selected or name in seen:
                raise ValueError("ESLint 报告包含范围外或重复文件")
            seen.add(name)
            for message in record["messages"]:
                issues.append(
                    finding(
                        name,
                        message.get("line") or 1,
                        lint_rule(message, "ESLINT-PARSE-OR-CONFIG"),
                        message["message"],
                    )
                )
        if seen != set(selected):
            raise ValueError("ESLint 报告未覆盖全部选定文件")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return dict(result, status="error", reason=f"ESLint 报告无效：{exc}")
    return dict(
        result,
        status="fail" if issues or result["status"] == "fail" else "pass",
        findings=issues,
        files=selected,
        report=str(report),
        scope="项目 ESLint 配置；警告也记为问题；忽略或缺少解析配置不得算作通过。",
    )


def frontend_docs(root, files, options, output):
    """运行 JavaScript 原生 JSDoc 契约规则与中文语义说明检查。

    Args:
        root: 目标工程根目录，需安装本地 ESLint 和 JSDoc 依赖。
        files: 扫描得到的相对路径到语言的映射。
        options: 超时、文件子集以及内部逐参数检查模式。
        output: 已创建的独立证据目录。
    """
    selected = [name for name, language in files.items() if language == "javascript"]
    if "files" in options:
        requested = options["files"]
        if not requested or set(requested) - set(selected):
            return dict(
                status="error",
                reason="frontend-docs.files 必须是扫描范围内的非空前端文件子集",
            )
        selected = sorted(set(requested))
    if not selected:
        return dict(status="not-applicable", reason="范围内无前端文件")
    roots = {
        file: str(directory)
        for directory, names in frontend_roots(root, selected, True).items()
        for file in names
    }
    manifest = output / "manifest.json"
    manifest.write_text(
        json.dumps(
            dict(
                root=str(root),
                dependencyRoots=roots,
                files=selected,
                parametersOnly=options.get("parameters_only", False),
            )
        ),
        encoding="utf-8",
    )
    report = output / "frontend-docs.json"
    result = execute(
        [
            "node",
            str(Path(__file__).with_name("frontend_docs.mjs")),
            str(manifest),
            str(report),
        ],
        root,
        output / "frontend-docs.log",
        options.get("timeout", 120),
    )
    if result["status"] != "pass":
        return dict(
            result,
            status="error",
            reason="JSDoc 检查无法执行，请核对 Node、ESLint、eslint-plugin-jsdoc、comment-parser 及 Vue 解析器；详情见日志",
        )
    issues, errors, seen, reviews = [], [], set(), []
    try:
        records = json.loads(report.read_text(encoding="utf-8"))
        if not isinstance(records, list):
            raise ValueError("文档检查报告必须为数组")
        for record in records:
            name = record["file"]
            if name not in selected or name in seen:
                raise ValueError("文档报告包含重复或范围外文件")
            seen.add(name)
            if "error" in record:
                errors.append(dict(file=name, reason=record["error"]))
            else:
                for message in record["messages"]:
                    if message.get("ruleId") == "supervisor/integer-precision":
                        reviews.append(
                            dict(
                                file=name,
                                line=message["line"],
                                rule="JS-INTEGER-PRECISION",
                                reason=message["message"],
                            )
                        )
                        continue
                    if message.get("fatal"):
                        errors.append(dict(file=name, reason=message["message"]))
                    issues.append(
                        finding(
                            name,
                            message.get("line") or 1,
                            lint_rule(message, "JS-DOC-PARSE"),
                            message["message"],
                        )
                        | {"column": message.get("column") or 1}
                    )
        if seen != set(selected):
            raise ValueError("文档报告未覆盖全部选定文件")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return dict(result, status="error", reason=f"文档检查报告无效：{exc}")
    return dict(
        result,
        status="error" if errors else "fail" if issues else "pass",
        findings=issues,
        unparsed=errors,
        exceptions=reviews,
        files=selected,
        dependency_roots=sorted(set(roots.values())),
        evidence=str(report),
        scope="JavaScript JSDoc 与 TypeScript 原生类型契约、中文说明及 Vue 静态 props/emits；简单内联回调不强制 JSDoc。异步失败、闭包、生命周期和语义真实性需人工审查。",
    )
