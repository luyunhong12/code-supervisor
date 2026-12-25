"""核对单个 Compose 文件的依赖关系和 Nginx 容器内代理目标。"""

from graphlib import CycleError, TopologicalSorter
import re
import shlex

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


def proxy_targets(text, locations=None, rewrites=None):
    """按 Nginx 块作用域展开已知 set 值，只校验代理的协议、主机和端口。

    Args:
        text: 单文件 Nginx 配置。
        locations: 可选输出，收集普通前缀与代理目标。
        rewrites: 可选输出，按代理行号保存同一块内的重写。
    """
    rules = [[]]
    prefixes = [None]
    scopes = [{}]
    conditional = [False]
    targets = []
    start = 0
    current_line = 1
    variable = re.compile(r"\$(?:\{(\w+)\}|(\w+))")

    def expand(match):
        """替换当前作用域中已有的变量，保留未知引用。

        Args:
            match: 变量名及花括号形式。
        """
        nonlocal remaining
        value = scopes[-1].get(match[1] or match[2], match[0])
        remaining -= len(value)
        if remaining < 0:
            raise CheckError("Nginx 变量展开过长")
        return value

    text = re.sub(r"""("[^"\n]*"|'[^'\n]*')|#[^\n]*""", r"\1", text)
    for token in re.finditer(r"""\$\{\w+\}|"[^"\n]*"|'[^'\n]*'|[{};]""", text):
        if token[0] not in ("{", "}", ";"):
            continue
        raw = text[start : token.start()]
        command = raw.lstrip()
        line = current_line + raw.count("\n", 0, len(raw) - len(command))
        current_line += raw.count("\n")
        start = token.end()
        if token[0] == "}":
            if len(scopes) == 1 or command:
                raise CheckError("Nginx 配置边界不完整")
            rules.pop()
            prefixes.pop()
            scopes.pop()
            conditional.pop()
            continue
        if not command:
            continue
        kind = command.split()[0]
        if kind in {"include", "upstream"}:
            raise CheckError("需要自包含且直接指向服务的 proxy_pass 配置")
        if token[0] == "{":
            match = re.fullmatch(r"location\s+(?:\^~\s+)?(/[\w./-]+)\s*", command)
            rules.append([])
            prefixes.append(match[1] if match else None)
            scopes.append(scopes[-1].copy())
            conditional.append(kind == "if")
            continue
        if kind == "rewrite":
            rules[-1].append(" ".join(command.split()))
        if kind not in {"set", "proxy_pass"}:
            continue
        try:
            parts = shlex.split(command)
        except ValueError as exc:
            raise CheckError("Nginx 代理配置引号无效") from exc
        remaining = 8192
        if kind == "set":
            if len(parts) != 3 or not re.fullmatch(r"\$\w+", parts[1]):
                raise CheckError("Nginx set 声明不完整")
            key = parts[1][1:]
            if conditional[-1]:
                scopes[-2].pop(key, None)
            scopes[-1][key] = variable.sub(expand, parts[2])
            if len(scopes[-1][key]) > 8192:
                raise CheckError("Nginx 变量展开过长")
        else:
            if len(parts) != 2:
                raise CheckError("Nginx 代理地址无效")
            value = variable.sub(expand, parts[1])
            value = re.sub(
                r"\$(?:request_uri|uri|\{request_uri\}|\{uri\})$", "/", value
            )
            if locations is not None and prefixes[-1]:
                locations.append((prefixes[-1], line, value))
                if rewrites is not None:
                    rewrites[line] = rules[-1]
            targets.append((line, value))
    if len(scopes) != 1 or text[start:].strip() or not targets:
        raise CheckError("需要自包含且直接指向服务的 proxy_pass 配置")
    return targets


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
    targets = proxy_targets(text)
    for line, address in targets:
        match = re.fullmatch(r"(https?)://([\w.-]+)(?::(\d+))?(?:/\S*)?", address)
        if not match:
            raise CheckError("仅支持指向 Compose 服务的静态 HTTP 代理")
        scheme, name, port = match.groups()
        target = int(port or (443 if scheme == "https" else 80))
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
