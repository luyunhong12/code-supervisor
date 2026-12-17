"""用 JDK 编译器的解析阶段检查 Java 源码。"""

from pathlib import Path

from ..checks import finding
from ..process import execute

SPRING_INDEX = Path(__file__).with_name("SpringIndex.java")


def java_static(root, files, options, output):
    """运行随包发布的解析器并逐文件核对结果。

    Args:
        root: 被检查的项目根目录。
        files: 扫描器选中的源码路径和语言。
        options: Java 语言版本、超时和可选文件子集。
        output: 保存文件清单、日志和解析记录的目录。
    """
    available = {name for name, language in files.items() if language == "java"}
    selected = sorted(set(options.get("files", available)))
    if not selected or set(selected) - available:
        raise ValueError("java-static.files 必须是扫描范围内的非空 Java 文件子集")
    paths = [str(root / name) for name in selected]
    if any("\n" in path or "\r" in path for path in paths):
        raise ValueError("Java 文件路径不能包含换行")
    manifest = output / "sources.txt"
    manifest.write_text("\n".join(paths), encoding="utf-8")
    report = output / "diagnostics.tsv"
    release = options.get("release", 8)
    result = execute(
        [
            "java",
            "--class-path",
            str(output),
            str(Path(__file__).with_name("JavaAudit.java")),
            str(manifest),
            str(report),
            str(release),
            str(options.get("javadoc", False)),
        ],
        output,
        output / "java.log",
        options.get("timeout", 120),
        finding_codes=(),
    )
    if result["status"] != "pass":
        return result
    issues = []
    seen = set()
    manual = []
    reviews = {
        "JAVA-CATCH-ASSERTION": "测试在正常路径末尾调用 fail，核对捕获类型是否过宽。",
        "JAVA-CATCH-TRANSLATION": "空 catch 后直接抛出统一异常，核对业务错误码和异常原因。",
        "JAVA-CATCH-REJECTION": "后继路径调用拒绝或关闭操作，核对目标连接与失败处理。",
        "JAVA-CATCH-FALLBACK": "异常后返回字面量默认值，核对是否允许降级及是否需要记录。",
        "JAVA-ARRAY-ASSIGNABILITY": "人工核对数组元素的赋值方向，当前判断目标类能否赋给元素类型。",
        "JAVA-FIRST-ELEMENT": "增强 for 在首个元素直接返回 instanceof 的结果，请人工核对是否需要遍历后续元素。",
    }
    messages = {
        "JAVA-DOC-SUMMARY": "公开方法或构造器缺少中文 Javadoc 说明。",
        "JAVA-DOC-RETURN": "缺少中文 @return 说明。",
        "JAVA-EMPTY-CATCH": "空 catch 块会吞掉异常，请明确处理异常。",
        "JAVA-EMPTY-IF": "if 条件后是空语句，请核实是否多写了分号。",
    }
    for row in report.read_text(encoding="utf-8").split("\n"):
        if not row:
            continue
        index, *fields = row.split("\t")
        if not index.isdecimal() or int(index) >= len(selected):
            raise ValueError("Java 报告文件索引无效")
        name = selected[int(index)]
        if fields == ["OK"]:
            if name in seen:
                raise ValueError("Java 报告重复记录文件")
            seen.add(name)
            continue
        if len(fields) == 2 and fields[1] in reviews:
            line, rule = fields
            manual.append(
                dict(
                    file=name,
                    line=int(line),
                    rule=rule,
                    reason=("人工复核 " if rule.startswith("JAVA-CATCH-") else "")
                    + reviews[rule],
                )
            )
            continue
        if len(fields) == 3 and fields[1] == "JAVA-SYNTAX":
            message = "Java 语法错误：" + fields.pop()
        elif len(fields) == 3 and fields[1] in {"JAVA-DOC-PARAM", "JAVA-DOC-THROWS"}:
            tag = "@param" if fields[1] == "JAVA-DOC-PARAM" else "@throws"
            message = f"缺少 {tag} {fields.pop()} 的中文说明。"
        elif len(fields) == 2 and fields[1] in messages:
            message = messages[fields[1]]
        else:
            raise ValueError("Java 诊断格式无效")
        line, rule = fields
        issues.append(finding(name, int(line), rule, message))
    if seen != set(selected):
        return dict(result, status="error", reason="Java 解析报告未覆盖全部选定文件")
    return dict(
        result,
        status="fail" if issues else "pass",
        files=selected,
        findings=issues,
        exceptions=manual,
        report=str(report),
        scope=f"Java {release} 语法、空 catch 和空 if 语句，复核数组赋值方向与循环首项返回，不解析类型或依赖。"
        + ("检查公开和受保护方法的中文 Javadoc。" if options.get("javadoc") else ""),
    )
