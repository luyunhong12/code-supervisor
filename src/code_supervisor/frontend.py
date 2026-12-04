"""通过工程本地 ESLint 检查前端源码，保存逐文件诊断及执行证据。"""

import json
from pathlib import Path

from .checks import finding
from .process import execute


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
    executable = root / "node_modules/eslint/bin/eslint.js"
    if not executable.is_file():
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
        root,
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
                        message.get("ruleId") or "ESLINT-PARSE-OR-CONFIG",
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
    manifest = output / "manifest.json"
    manifest.write_text(
        json.dumps(
            dict(
                root=str(root),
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
    issues, errors, seen = [], [], set()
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
                    if message.get("fatal"):
                        errors.append(dict(file=name, reason=message["message"]))
                    issues.append(
                        finding(
                            name,
                            message.get("line") or 1,
                            message.get("ruleId") or "JS-DOC-PARSE",
                            message["message"],
                        )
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
        files=selected,
        evidence=str(report),
        scope="JavaScript JSDoc 与 TypeScript 原生类型契约、中文说明及 Vue 静态 props/emits；简单内联回调不强制 JSDoc。异步失败、闭包、生命周期和语义真实性需人工审查。",
    )
