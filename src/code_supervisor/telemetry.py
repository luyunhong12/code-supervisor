"""核对仿真端和消费端观测到的消息与 Java DTO 的字段契约。"""

import math
import uuid

from .checks import finding
from .java import SPRING_INDEX
from .runtime_contracts import read_json, workspace
from .tasks import CheckError, argv, run, save


def compatible(kind, value):
    """检查基本 JSON 类型和跨 JavaScript 传输的整数精度。

    Args:
        kind: DTO 声明的字段类型。
        value: 实际解码的消息字段。
    """
    if kind == "String":
        return isinstance(value, str)
    if kind in {"boolean", "Boolean"}:
        return type(value) is bool
    if kind in {"int", "Integer"}:
        return type(value) is int and -(2**31) <= value < 2**31
    if kind in {"long", "Long"}:
        return type(value) is int and abs(value) < 2**53
    if kind in {"double", "Double", "float", "Float"}:
        return (
            type(value) in {int, float}
            and math.isfinite(value)
            and (kind not in {"float", "Float"} or abs(value) <= 3.4028234663852886e38)
        )
    raise CheckError(f"未支持的 DTO 字段类型 {kind}")


def inspect_frames(dto, fields, data, nonce):
    """核对本次运行标识、消息顺序、字段和两端观测值。

    Args:
        dto: 相对 DTO 路径。
        fields: 从 JDK 提取的字段和类型。
        data: 可信运行程序提供的两端观测。
        nonce: 当前运行标识。
    """
    if data.get("run_id") != nonce or not all(
        isinstance(data.get(side), list) and data[side]
        for side in ("emitted", "received")
    ):
        raise CheckError("消息报告缺少两端记录或运行标识不匹配")
    issues = []
    for side in ("emitted", "received"):
        for index, frame in enumerate(data[side], 1):
            if not isinstance(frame, dict):
                raise CheckError("消息必须为扁平 JSON 对象")
            invalid = set(frame) ^ set(fields)
            for name in fields.keys() & frame.keys():
                if not compatible(fields[name], frame[name]):
                    invalid.add(name)
            if invalid:
                issues.append(
                    finding(
                        dto,
                        1,
                        "DTO-FIELDS",
                        f"{side} 第 {index} 帧字段或类型不匹配 {sorted(invalid)}",
                    )
                )
    if data["emitted"] != data["received"]:
        issues.append(finding(dto, 1, "MESSAGE-ORDER", "收发帧数、顺序或字段值不一致"))
    return issues


def dto_fields(work, dto, output, options):
    """通过 JDK 解析字段，拒绝空清单和重复字段。

    Args:
        work: 可读取 DTO 的工程目录。
        dto: 相对 Java 源文件名。
        output: 独立的证据目录。
        options: 语法版本和超时配置。
    """
    if "\n" in str(work / dto) or "\r" in str(work / dto):
        raise CheckError("DTO 路径不能换行")
    manifest = output / "sources.txt"
    manifest.write_text(str(work / dto), encoding="utf-8")
    index = output / "fields.tsv"
    timeout = options.get("timeout", 120)
    run(
        [
            "java",
            "--class-path",
            str(output),
            str(SPRING_INDEX),
            str(manifest),
            str(index),
            str(options.get("release", 8)),
            "dto",
        ],
        work,
        output,
        "dto",
        timeout,
    )
    pairs = [row.split("\t") for row in index.read_text().splitlines()]
    fields = dict(pairs)
    if not fields or len(fields) != len(pairs):
        raise CheckError("DTO 字段为空或重复")
    return fields


def messages(root, files, options, output):
    """提取 DTO 字段并在隔离副本中运行消息场景。

    Args:
        root: 被检查的工程根目录。
        files: 扫描到的各语言文件。
        options: DTO、场景命令、构建输入和超时。
        output: 本次独立证据目录。
    """
    dto = options["dto"]
    if files.get(dto) != "java" or "\n" in str(root / dto) or "\r" in str(root / dto):
        raise CheckError("DTO 必须是扫描范围内的 Java 文件")
    work = workspace(root, files, options, output)
    fields = dto_fields(work, dto, output, options)
    timeout = options.get("timeout", 120)
    nonce = uuid.uuid4().hex
    report = output / "frames.json"
    command = argv(options, "argv", {"{run_id}": nonce, "{report}": str(report)})
    run(command, work, output, "messages", timeout)
    data = read_json(report)
    issues = inspect_frames(dto, fields, data, nonce)
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        report=save(
            output, "message-summary", dict(fields=fields, frames=len(data["emitted"]))
        ),
        scope=f"核对 {len(data['emitted'])} 帧与 {len(fields)} 个 DTO 字段。",
    )
