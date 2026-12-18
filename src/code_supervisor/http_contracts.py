"""沿 Gateway 的 Path 和 StripPrefix 规则核对前端调用与 Spring MVC 声明。"""

import json
from pathlib import Path
import re
from xml.etree.ElementTree import ParseError

import yaml

from .checks import finding
from .config import inside
from .process import execute
from .spring import gateway_config, service_contract, spring
from .tasks import CheckError, save


def routing(root, options):
    """读取唯一静态路径前缀与服务名。

    Args:
        root: 工程根目录。
        options: 服务契约路径和工具选项。
    """
    gateway = gateway_config(root, service_contract(root, options))
    if gateway.get("default-filters"):
        raise CheckError("不能静态推断全局过滤器")
    routes = []
    for route in gateway["routes"]:
        predicates = route["predicates"]
        filters = [
            item
            for item in route.get("filters", [])
            if item not in ("CacheRequestFilter", "ValidateCodeFilter")
        ]
        if (
            len(predicates) != 1
            or len(filters) > 1
            or not isinstance(predicates[0], str)
            or not predicates[0].startswith("Path=")
            or (filters and not isinstance(filters[0], str))
        ):
            raise CheckError("仅支持单一 Path 和可选 StripPrefix")
        strip = re.fullmatch(
            r"StripPrefix=(\d+)", filters[0] if filters else "StripPrefix=0"
        )
        for entry in dict.fromkeys(predicates[0][5:].split(",")):
            path = re.fullmatch(r"(/[\w./-]*)/\*\*", entry.strip())
            if not path or not strip or not route["uri"].startswith("lb://"):
                raise CheckError("不能静态推断网关映射")
            routes.append((path[1], int(strip[1]), route["uri"][5:]))
    if not routes:
        raise CheckError("网关路由为空")
    return routes


class Unresolved(CheckError):
    """调用已识别，但动态参数无法完成静态核对。"""


def mismatch(call, routes, endpoints, *, partial=False):
    """解析网关转发路径并判定服务端匹配是否唯一。

    Args:
        call: 前端调用地址、方法和查询参数名。
        routes: 已验证的路径前缀、剥离段数、服务名列表。
        endpoints: 从 Controller 提取的方法签名。
        partial: Spring 索引是否有未解析项。
    """
    path = call["path"]
    matches = [
        (strip, service)
        for prefix, strip, service in routes
        if path == prefix or path.startswith(prefix + "/")
    ]
    if len(matches) != 1:
        return "找不到唯一网关路由"
    strip, service = matches[0]
    parts = path.split("/")[1 + strip :]
    matches = []
    for endpoint in endpoints:
        if endpoint["service"] != service or endpoint["verb"] not in (
            call["verb"],
            "*",
        ):
            continue
        pattern = endpoint["path"].split("/")[1:]
        if len(parts) == len(pattern) and all(
            a == b or (b and re.fullmatch(r"\{[\w]+\}", a))
            for a, b in zip(pattern, parts)
        ):
            rank = (endpoint["path"].count("{"), endpoint["verb"] == "*")
            matches.append((rank, endpoint))
    if matches:
        best = min(rank for rank, _ in matches)
        matches = [item for rank, item in matches if rank == best]
    if not matches and partial:
        raise Unresolved("Spring 索引不完整，无法确定 Controller")
    if len(matches) != 1:
        return f"{service} 未匹配唯一 Controller 方法"
    endpoint = matches[0]
    bindings = {
        item.split(":")[1]: item.split(":")[2]
        for item in endpoint["params"]
        if item.startswith("PathVariable:")
    }
    for template, value in zip(endpoint["path"].split("/")[1:], parts):
        key = template.strip("{}")
        kind = bindings.get(key)
        if (
            template.startswith("{")
            and kind in {"int", "Integer", "long", "Long"}
            and "{" not in value
            and "%" not in value
        ):
            bits = 32 if kind in {"int", "Integer"} else 64
            limit = 1 << (bits - 1)
            if (
                not re.fullmatch(r"[+-]?[0-9]+", value)
                or not -limit <= int(value) < limit
            ):
                return f"路径参数 {key} 无法按 {kind} 绑定"
    uploads = {
        item.split(":")[1]
        for item in endpoint["params"]
        if item.startswith("RequestParam:")
        and re.search(r"\bMultipartFile\b", item.split(":")[-1])
    }
    if uploads:
        raise Unresolved("需核对 multipart 表单文件字段 " + ", ".join(sorted(uploads)))
    required = {
        item.split(":")[1]
        for item in endpoint["params"]
        if item.startswith("RequestParam:")
    }
    missing = required - set(call["params"])
    if missing and call.get("paramsDynamic"):
        raise Unresolved("动态查询参数需确认 " + ", ".join(sorted(missing)))
    if missing:
        return "缺少必填查询参数 " + ", ".join(sorted(missing))
    return None


def http(root, files, options, output):
    """核对已选脚本的请求，未提取到调用时拒绝通过。

    Args:
        root: 被检查的工程根目录。
        files: 扫描器识别的各语言源码。
        options: 服务清单、前端相对路径和超时。
        output: 本次检查输出目录。
    """
    front = inside(root, options.get("frontend", "."))
    if not front.is_dir():
        raise CheckError("前端目录不存在")
    scripts = sorted(
        name
        for name, lang in files.items()
        if lang == "javascript" and (root / name).is_relative_to(front)
    )
    if not scripts:
        raise CheckError("前端目录中没有选定的脚本")
    errors = (
        ParseError,
        CheckError,
        ValueError,
        OSError,
        KeyError,
        TypeError,
        yaml.YAMLError,
    )
    try:
        server = spring(root, files, options, output)
    except errors as exc:
        server = dict(status="error", reason=str(exc))
    issues = list(server.get("findings", []))
    incomplete = list(server.get("unparsed", []))
    if not incomplete and (
        server["status"] not in {"pass", "fail"} or "endpoints" not in server
    ):
        incomplete.append(
            dict(
                stage="spring",
                reason=server.get("reason") or "Spring 索引不完整",
                log=server.get("log"),
            )
        )
    try:
        routes = routing(root, options)
    except errors as exc:
        incomplete.append(dict(stage="gateway", reason=str(exc)))
        routes = None
    manifest = save(output, "scripts", scripts)
    report = output / "requests.json"
    result = execute(
        [
            "node",
            str(Path(__file__).with_name("requests.mjs")),
            str(front),
            manifest,
            str(report),
        ],
        root,
        output / "requests.log",
        options.get("timeout", 120),
        finding_codes=(),
    )
    if result["status"] != "pass":
        return dict(
            result, findings=issues, unparsed=incomplete, spring_status=server["status"]
        )
    records = json.loads(report.read_text())
    if sorted(row["file"] for row in records) != scripts:
        raise CheckError("脚本解析报告漏扫或重复")
    count = checked = dynamic = 0
    partial = server["status"] == "error" or bool(server.get("unparsed"))
    for row in records:
        incomplete.extend(
            dict(item, file=row["file"]) for item in row.get("unparsed", [])
        )
        for call in row["calls"]:
            count += 1
            dynamic += bool(call.get("paramsDynamic"))
            if routes is None or "endpoints" not in server:
                continue
            try:
                reason = mismatch(call, routes, server["endpoints"], partial=partial)
            except Unresolved as exc:
                incomplete.append(
                    dict(file=row["file"], line=call["line"], reason=str(exc))
                )
                continue
            checked += 1
            if reason:
                issues.append(
                    finding(
                        row["file"],
                        call["line"],
                        "HTTP-CONTRACT",
                        f"{call['verb']} {call['path']} {reason}",
                    )
                )
    if not count and not incomplete:
        raise CheckError("未识别到支持的 Axios 或 request 调用")
    if incomplete:
        result.update(
            status="error", reason=f"HTTP 契约未完整核对，{len(incomplete)} 项待确认"
        )
    elif issues or server["status"] == "fail":
        result.update(status="fail")
    return dict(
        result,
        findings=issues,
        report=str(report),
        spring_status=server["status"],
        unparsed=incomplete,
        checked_requests=checked,
        extracted_requests=count,
        dynamic_params=dynamic,
        scope=f"从 {count} 处已提取的请求中核对 {checked} 处方法、路径和显式必填查询参数。"
        f"{dynamic} 处含动态参数。仅按静态网关声明核对，不执行过滤器。",
    )
