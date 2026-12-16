"""核对单个 Compose 文件的依赖关系和 Nginx 容器内代理目标。"""

from graphlib import CycleError, TopologicalSorter
import re

import yaml

from .checks import finding
from .config import inside
from .tasks import CheckError


def ports(service):
    """获取 Compose 声明的容器 TCP 端口，不使用主机映射端口。

    Args:
        service: 目标服务的 Compose 配置。
    """
    result = set()
    for row in service.get("ports", []) + service.get("expose", []):
        if isinstance(row, dict):
            port = str(row["target"])
            protocol = row.get("protocol", "tcp")
        else:
            address, _, protocol = str(row).partition("/")
            port = address.rsplit(":", 1)[-1]
        if not port.isdecimal() or not 1 <= int(port) <= 65535:
            raise CheckError("仅支持单个静态容器端口")
        if protocol in {"", "tcp"}:
            result.add(int(port))
    return result


def compose(root, files, options, output):
    """核对 depends_on、健康条件和显式代理端口。

    Args:
        root: 工程根目录。
        files: 业务源码映射，配置路径由设置指定。
        options: compose、nginx 配置路径及代理服务名。
        output: 本轮报告目录。
    """
    path, nginx, proxy = (options[key] for key in ("compose", "nginx", "proxy"))
    if "files" in options:
        raise CheckError("compose-links 按配置文件核对，不使用 files")
    document = yaml.safe_load(inside(root, path).read_text(encoding="utf-8"))
    services = document["services"]
    if not isinstance(services, dict) or proxy not in services or "include" in document:
        raise CheckError("需要单一 Compose 文件和已声明的代理服务")
    issues = []
    graph = TopologicalSorter()
    for name, service in services.items():
        deps = service.get("depends_on", [])
        if isinstance(deps, list):
            deps = dict.fromkeys(deps, {})
        if not isinstance(deps, dict):
            raise CheckError("depends_on 格式无效")
        graph.add(name, *deps)
        for dep, condition in deps.items():
            if not isinstance(condition, dict) or condition.get(
                "condition", "service_started"
            ) not in {
                "service_started",
                "service_healthy",
                "service_completed_successfully",
            }:
                raise CheckError(f"{name} 到 {dep} 的依赖条件无效")
            if dep not in services:
                issues.append(
                    finding(
                        path, 1, "COMPOSE-DEPENDENCY", f"{name} 依赖未定义服务 {dep}"
                    )
                )
            elif condition.get("condition") == "service_healthy":
                health = services[dep].get("healthcheck", {})
                if (
                    health.get("disable")
                    or not health.get("test")
                    or health["test"] == ["NONE"]
                    or isinstance(health["test"], list)
                    and (
                        len(health["test"]) < 2
                        or health["test"][0] not in {"CMD", "CMD-SHELL"}
                    )
                ):
                    issues.append(
                        finding(
                            path,
                            1,
                            "COMPOSE-HEALTH",
                            f"{name} 要求 {dep} 健康，但未显式声明有效健康检查",
                        )
                    )
    try:
        graph.prepare()
    except CycleError as exc:
        issues.append(
            finding(path, 1, "COMPOSE-CYCLE", "循环依赖 " + " → ".join(exc.args[1]))
        )
    text = inside(root, nginx).read_text(encoding="utf-8")
    text = re.sub(r"#[^\n]*", "", text)
    targets = list(re.finditer(r"\bproxy_pass\s+([^;]+);", text))
    if (
        not targets
        or len(targets) != len(re.findall(r"\bproxy_pass\b", text))
        or re.search(r"\b(include|upstream)\s", text)
    ):
        raise CheckError("需要自包含且直接指向服务的 proxy_pass 配置")
    for item in targets:
        match = re.fullmatch(
            r"(https?)://([\w.-]+)(?::(\d+))?(?:/\S*)?", item[1].strip()
        )
        if not match:
            raise CheckError("仅支持指向 Compose 服务的静态 HTTP 代理")
        scheme, name, port = match.groups()
        target = int(port or (443 if scheme == "https" else 80))
        line = text.count("\n", 0, item.start()) + 1
        if name not in services:
            issues.append(
                finding(nginx, line, "PROXY-SERVICE", f"代理目标 {name} 不在服务清单内")
            )
            continue
        if target not in ports(services[name]):
            issues.append(
                finding(
                    nginx,
                    line,
                    "PROXY-PORT",
                    f"{name} 未在 ports 或 expose 声明容器 TCP 端口 {target}",
                )
            )
        networks = []
        for service in (services[proxy], services[name]):
            if "network_mode" in service:
                raise CheckError("不支持 network_mode 网络拓扑")
            networks.append(set(service.get("networks") or ["default"]))
        if not networks[0] & networks[1]:
            issues.append(
                finding(nginx, line, "PROXY-NETWORK", f"{proxy} 和 {name} 没有共享网络")
            )
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        scope=f"静态核对 {len(services)} 个服务、{len(targets)} 个直接代理。未启动容器。",
    )
