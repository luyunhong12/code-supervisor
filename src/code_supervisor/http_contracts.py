"""沿 Gateway 的 Path 和 StripPrefix 规则核对前端调用与 Spring MVC 声明。"""

import json
from pathlib import Path
import re

import yaml

from .checks import finding
from .config import inside
from .process import execute
from .spring import spring
from .tasks import CheckError, save


def routing(root, options):
    """读取唯一静态路径前缀与服务名。

    Args:
        root: 工程根目录。
        options: 服务契约路径和工具选项。
    """
    config = json.loads(inside(root, options["contract"]).read_text())
    gateway = yaml.safe_load(inside(root, config["gateway"]).read_text())["spring"][
        "cloud"
    ]["gateway"]
    if gateway.get("default-filters"):
        raise CheckError("不能静态推断全局过滤器")
    routes = []
    for route in gateway["routes"]:
        predicates = route["predicates"]
        filters = route.get("filters", [])
        if len(predicates) != 1 or len(filters) > 1:
            raise CheckError("仅支持单一 Path 和可选 StripPrefix")
        path = re.fullmatch(r"Path=(/[\w./-]*)/\*\*", predicates[0])
        strip = re.fullmatch(
            r"StripPrefix=(\d+)", filters[0] if filters else "StripPrefix=0"
        )
        if not path or not strip or not route["uri"].startswith("lb://"):
            raise CheckError("不能静态推断网关映射")
        routes.append((path[1], int(strip[1]), route["uri"][5:]))
    return routes


def mismatch(call, routes, endpoints):
    """解析网关转发路径并判定服务端匹配是否唯一。

    Args:
        call: 前端调用地址、方法和查询参数名。
        routes: 已验证的路径前缀、剥离段数、服务名列表。
        endpoints: 从 Controller 提取的方法签名。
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
        if endpoint["service"] != service or endpoint["verb"] != call["verb"]:
            continue
        pattern = endpoint["path"].split("/")[1:]
        if len(parts) == len(pattern) and all(
            a == b or (b and re.fullmatch(r"\{[\w]+\}", a))
            for a, b in zip(pattern, parts)
        ):
            matches.append(endpoint)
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
    required = {
        item.split(":")[1]
        for item in matches[0]["params"]
        if item.startswith("RequestParam:")
    }
    missing = required - set(call["params"])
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
    server = spring(root, files, options, output)
    if server["status"] != "pass":
        return server
    routes = routing(root, options)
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
        return result
    records = json.loads(report.read_text())
    if sorted(row["file"] for row in records) != scripts:
        raise CheckError("脚本解析报告漏扫或重复")
    count = 0
    issues = []
    for row in records:
        for call in row["calls"]:
            count += 1
            reason = mismatch(call, routes, server["endpoints"])
            if reason:
                issues.append(
                    finding(
                        row["file"],
                        call["line"],
                        "HTTP-CONTRACT",
                        f"{call['verb']} {call['path']} {reason}",
                    )
                )
    if not count:
        raise CheckError("未识别到支持的 Axios 或 request 调用")
    return dict(
        result,
        status="fail" if issues else "pass",
        findings=issues,
        report=str(report),
        scope=f"核对 {count} 处静态请求的方法、路径和显式必填查询参数。",
    )
