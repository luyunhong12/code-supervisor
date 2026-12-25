"""核对显式列出的 Spring 服务、网关路由、Feign 接口和 MyBatis 映射。"""

from collections import Counter
import json
from pathlib import Path
import re
from xml.etree import ElementTree

import yaml

from .checks import finding
from .config import inside
from .java import SPRING_INDEX
from .process import execute
from .tasks import CheckError, selected_files


def expand(text, properties, visiting=()):
    """只读取显式配置和占位符默认值，不读取主机环境或运行 SpEL。

    Args:
        text: 待解析的标量。
        properties: 从 YAML 与契约合并的属性。
        visiting: 已经访问的键，用于识别循环引用。
    """
    if (
        not isinstance(text, str)
        or "#{" in text
        or len(visiting) > 24
        or len(text) > 4096
    ):
        raise CheckError("不支持的 Spring 表达式")
    start = 0
    while (i := text.find("${", start)) >= 0:
        depth = 1
        for pos in range(i + 2, len(text)):
            depth += (text[pos] == "{") - (text[pos] == "}")
            if not depth:
                end = pos + 1
                break
        else:
            raise CheckError("配置占位符未闭合")
        key, sep, default = text[i + 2 : end - 1].partition(":")
        if not re.fullmatch(r"[\w.-]+", key) or key in visiting:
            raise CheckError("配置占位符无效或存在循环引用")
        if key in properties:
            value = properties[key]
        elif sep:
            value = default
        else:
            raise CheckError(f"缺少配置项 {key}")
        value = expand(value, properties, visiting + (key,))
        text = text[:i] + value + text[end:]
        if len(text) > 4096:
            raise CheckError("配置展开超限")
        start = i + len(value)
    if "${" in text or "#{" in text or any(ord(c) < 32 for c in text):
        raise CheckError("不支持的配置表达式")
    return text


def attributes(data, prefix=""):
    """将配置映射中的标量展开为点分属性，忽略路由列表。

    Args:
        data: 配置文档。
        prefix: 当前属性前缀。
    """
    if not isinstance(data, dict) or len(prefix) > 4096 or prefix.count(".") > 48:
        raise CheckError("Spring 配置需为有限层级的映射")
    result = {}
    for key, value in data.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            result.update(attributes(value, name + "."))
        elif isinstance(value, (str, int, float)):
            result[name] = str(value)
    return result


def nacos_documents(path):
    """读取 Nacos MySQL 导出中的单行 YAML 记录，保留同名配置以识别歧义。

    Args:
        path: 项目内的配置导出文件。
    """
    escapes = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "'": "'", '"': '"'}

    def decode(match):
        """转换 MySQL 字符串转义。

        Args:
            match: 转义字符或成对的单引号。
        """
        return escapes.get(match[1], match[0]) if match[1] else "'"

    pattern = re.compile(
        r"(?i)^\s*INSERT\s+INTO\s+`?config_info`?\s+VALUES\s*\(\s*\d+\s*,\s*'([^'\n]+\.ya?ml)'\s*,\s*'[^'\n]+'\s*,\s*'((?:[^'\\]|\\.|'')*)'\s*,"
    )
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            match = pattern.match(line)
            if match:
                yield match[1], re.sub(r"\\(.)|''", decode, match[2])


def nacos_properties(name, local, rows):
    """按导入的完整 Data ID 或服务名和启用的配置环境匹配，拒绝歧义。

    Args:
        name: 服务名。
        local: 当前服务的本地属性。
        rows: SQL 文件中的配置记录。
    """
    source = local.get("spring.config.import", "")
    if source.startswith(("nacos:", "optional:nacos:")):
        target = expand(source.removeprefix("optional:").removeprefix("nacos:"), local)
        matches = [text for key, text in rows if key == target]
        if not matches and not source.startswith("optional:"):
            raise CheckError("缺少导入的 Nacos 配置")
    elif source:
        return {}
    else:
        active = expand(local.get("spring.profiles.active", ""), local)
        target = f"{name}-{active}" if active else name
        matches = [
            text for key, text in rows if key in (target + ".yml", target + ".yaml")
        ]
    if len(matches) > 1:
        raise CheckError("Nacos 配置存在重名记录")
    if not matches:
        return {}
    try:
        return attributes(yaml.safe_load(matches[0]))
    except yaml.YAMLError as exc:
        raise CheckError("无法解析 Nacos 配置") from exc


def gateway_document(path):
    """读取独立 YAML 或唯一的 Nacos 网关配置。

    Args:
        path: 项目内的配置文件。
    """
    if path.suffix.lower() != ".sql":
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    rows = [text for name, text in nacos_documents(path) if "gateway" in name.lower()]
    if len(rows) != 1:
        raise CheckError("无法唯一确定 Nacos 网关配置")
    try:
        return yaml.safe_load(rows[0])
    except yaml.YAMLError as exc:
        raise CheckError("无法解析 Nacos 网关配置") from exc


def gateway_config(root, contract):
    """按网关配置与显式属性展开转发相关字段。

    Args:
        root: 项目根目录。
        contract: 服务清单。
    """
    doc = gateway_document(inside(root, contract["gateway"]))
    props = attributes(doc) | attributes(contract.get("properties", {}))
    gateway = doc["spring"]["cloud"]["gateway"]
    if "routes" not in gateway and isinstance(gateway.get("server"), dict):
        webflux = gateway["server"].get("webflux")
        if isinstance(webflux, dict) and "routes" in webflux:
            gateway = {**gateway, **webflux}
    if not isinstance(gateway.get("routes"), list):
        raise CheckError("未找到可解析的网关路由列表")
    for route in gateway["routes"]:
        route["uri"] = expand(route["uri"], props)
        for key in ("predicates", "filters"):
            if key in route:
                route[key] = [
                    expand(entry, props) if isinstance(entry, str) else entry
                    for entry in route[key]
                ]
    return gateway


def service_names(root, config, issues, properties=None, contexts=None):
    """读取单文档 Spring YAML 中的应用名和 Nacos 服务名。

    Args:
        root: 工程根目录。
        config: 服务源码目录到 YAML 路径的映射。
        issues: 收集服务名冲突。
        properties: 服务清单中的公共配置。
        contexts: 按服务根目录保存独立属性集。
    """
    names = {}
    for folder, path in config.items():
        base = inside(root, folder)
        if not base.is_dir():
            raise CheckError(f"服务目录无效 {folder}")
        data = yaml.safe_load(inside(root, path).read_text())
        props = attributes(data) | attributes(properties or {})
        if contexts is not None:
            contexts[base] = props
        name = expand(props["spring.application.name"], props)
        actual = expand(props.get("spring.cloud.nacos.discovery.service", name), props)
        if not re.fullmatch(r"[\w.-]+", name) or name in names.values():
            raise CheckError(f"动态或重复服务名 {name}")
        if actual != name:
            issues.append(
                finding(
                    path,
                    1,
                    "NACOS-NAME",
                    f"应用 {name} 与注册名称 {actual} 不一致，请核实别名",
                )
            )
        names[base] = name
    return names


def mapper_ids(root, paths):
    """按完整命名空间索引 SQL 语句。

    Args:
        root: 工程根目录。
        paths: 已登记的 Mapper XML 列表。
    """
    ids = Counter()
    for path in paths:
        mapper = ElementTree.parse(inside(root, path)).getroot()
        if mapper.tag != "mapper":
            raise CheckError(f"无效 Mapper XML {path}")
        for node in mapper:
            if node.tag in {"select", "insert", "update", "delete"}:
                ids[mapper.attrib["namespace"], node.attrib["id"]] += 1
    return ids


def service_contract(root, options):
    """读取并校验内嵌或独立 JSON 服务清单。

    Args:
        root: 被检查的工程根目录。
        options: 含 contract 的配置项。
    """
    contract = options["contract"]
    if isinstance(contract, str):
        contract = json.loads(inside(root, contract).read_text())
    if (
        not isinstance(contract, dict)
        or not isinstance(contract.get("services"), dict)
        or not isinstance(contract.get("properties", {}), dict)
        or not isinstance(contract.get("mappers", []), list)
        or set(contract)
        - {"services", "gateway", "mappers", "require_permissions", "properties"}
        or type(contract.get("require_permissions", False)) is not bool
    ):
        raise CheckError("服务清单字段无效")
    return contract


def spring(root, files, options, output):
    """通过 JDK 索引检查显式服务边界内的静态映射。

    Args:
        root: 被检查的工程根目录。
        files: 扫描得到的源码及语言。
        options: 服务清单、语法版本及文件范围。
        output: 本次证据和索引目录。
    """
    contract = service_contract(root, options)
    issues = []
    contexts = {}
    properties = contract.get("properties", {})
    defaults = attributes(properties)
    services = service_names(root, contract["services"], issues, properties, contexts)
    gateway_roots = {
        inside(root, folder)
        for folder, path in contract["services"].items()
        if path == contract.get("gateway")
    }
    unparsed = []
    if str(contract.get("gateway", "")).lower().endswith(".sql"):
        rows = list(nacos_documents(inside(root, contract["gateway"])))
        for folder, name in services.items():
            try:
                remote = nacos_properties(name, contexts[folder], rows)
                contexts[folder] = contexts[folder] | remote | defaults
            except CheckError as exc:
                unparsed.append(
                    dict(file=contract["gateway"], line=1, reason=f"{name} {exc}")
                )
    statements = mapper_ids(root, contract.get("mappers", []))
    selected = selected_files(root, files, options, "java")
    manifest = output / "sources.txt"
    index = output / "spring.tsv"
    if any("\n" in str(root / name) or "\r" in str(root / name) for name in selected):
        raise CheckError("源码路径含换行")
    manifest.write_text(
        "\n".join(str(root / name) for name in selected), encoding="utf-8"
    )
    result = execute(
        [
            "java",
            "--class-path",
            str(output),
            str(SPRING_INDEX),
            str(manifest),
            str(index),
            str(options.get("release", 8)),
        ],
        output,
        output / "spring.log",
        options.get("timeout", 120),
        finding_codes=(),
    )
    if result["status"] != "pass":
        return result
    functional = []
    endpoint_guards = {}
    client_guards = []
    endpoints = {}
    clients = []
    seen = []
    mapped = 0
    for row in index.read_text(encoding="utf-8").splitlines():
        path, raw, kind, *fields = row.split("\t")
        file = Path(path).relative_to(root).as_posix()
        line = int(raw)
        if kind == "done":
            seen.append(file)
        elif kind == "unresolved":
            unparsed.append(
                dict(
                    file=file,
                    line=line,
                    reason=f"方法 {fields[0]} 存在无法确定的注解表达式或常量",
                )
            )
        elif kind == "functional":
            owners = [
                folder for folder in services if Path(path).is_relative_to(folder)
            ]
            if len(owners) == 1:
                functional.append(
                    dict(
                        gateway=owners[0] in gateway_roots
                        or any(
                            key.startswith("spring.cloud.gateway.")
                            for key in contexts[owners[0]]
                        ),
                        service=services[owners[0]],
                        verb=fields[0],
                        path=fields[1],
                        file=file,
                        line=line,
                    )
                )
            else:
                unparsed.append(
                    dict(file=file, line=line, reason="函数式路由所属服务不明确")
                )
        elif kind == "transaction":
            issues.append(
                finding(
                    file,
                    line,
                    "SPRING-TRANSACTION",
                    f"{fields[0]} 非公开或静态方法可能无法通过 Spring 代理开启事务",
                )
            )
        elif kind == "mapper":
            mapped += 1
            if statements[tuple(fields)] != 1:
                issues.append(
                    finding(
                        file,
                        line,
                        "MYBATIS-ID",
                        f"{'.'.join(fields)} 缺少唯一 XML 语句",
                    )
                )
        elif kind in {"endpoint", "client"}:
            service, verb, url, params, guarded = fields
            owners = [
                folder for folder in services if Path(path).is_relative_to(folder)
            ]
            try:
                if verb == "*":
                    raise CheckError("需要明确 HTTP 方法")
                if len(owners) > 1 or (not owners and kind == "endpoint"):
                    raise CheckError("无法唯一确定所属服务")
                props = contexts[owners[0]] if owners else defaults
                url = re.sub("/+", "/", expand(url, props))
                signature = sorted(
                    expand(param, props) for param in params.split(";") if param
                )
                if kind == "client":
                    clients.append(
                        (file, line, (expand(service, props), verb, url), signature)
                    )
                    continue
            except CheckError as exc:
                unparsed.append(dict(file=file, line=line, reason=str(exc)))
                continue
            key = (services[owners[0]], verb, url)
            if key in endpoints:
                endpoint_guards.pop(key, None)
                issues.append(
                    finding(file, line, "SPRING-DUPLICATE", f"重复映射 {key}")
                )
            else:
                endpoint_guards[key] = dict(
                    controller=file, controller_line=line, guard=guarded
                )
            endpoints[key] = signature
            if contract.get("require_permissions") and guarded != "true":
                message = "缺少 RequiresPermissions 或 InnerAuth 声明"
                if guarded not in {"false", ""}:
                    message += f"，发现内部拒绝分支 {guarded}，需核对授权范围"
                issue = finding(file, line, "RUOYI-PERMISSION", message)
                if guarded not in {"false", ""}:
                    issue["internal_guard"] = guarded
                issues.append(issue)
        else:
            raise CheckError("未知 Spring 索引记录")
    if sorted(seen) != sorted(selected) or not (
        clients or endpoints or functional or mapped or issues or unparsed
    ):
        raise CheckError("Spring 索引不完整或未发现可检查声明")
    for file, line, key, signature in clients:
        if endpoints.get(key) == signature and key in endpoint_guards:
            client_guards.append(
                dict(
                    client=file,
                    line=line,
                    service=key[0],
                    verb=key[1],
                    path=key[2],
                    **endpoint_guards[key],
                )
            )
        if endpoints.get(key) != signature:
            issues.append(
                finding(file, line, "FEIGN-CONTRACT", f"服务映射或绑定参数不一致 {key}")
            )
    if "gateway" in contract:
        path = contract["gateway"]
        try:
            routes = gateway_config(root, contract)["routes"]
        except CheckError as exc:
            unparsed.append(dict(file=path, line=1, reason=str(exc)))
            routes = None
        if routes == []:
            raise CheckError("网关路由为空")
        for route in routes or []:
            uri = route["uri"]
            if not uri.startswith("lb://") or uri[5:] not in services.values():
                issues.append(
                    finding(path, 1, "GATEWAY-SERVICE", f"未匹配已登记服务 {uri}")
                )
    return dict(
        result,
        status="error" if unparsed else "fail" if issues else "pass",
        unparsed=unparsed,
        reason=(
            f"{len(unparsed)} 处 Spring 声明未解析，首项 {unparsed[0]}"
            if unparsed
            else ""
        ),
        findings=issues,
        report=str(index),
        client_guards=client_guards,
        functional_routes=functional,
        endpoints=[
            dict(service=k[0], verb=k[1], path=k[2], params=v)
            for k, v in endpoints.items()
        ],
        scope=f"Controller 映射 {len(endpoints)}，Feign 方法 {len(clients)}，Mapper 方法 {mapped}。仅核对静态声明。",
    )
