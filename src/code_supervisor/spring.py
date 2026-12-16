"""核对显式列出的 Spring 服务、网关路由、Feign 接口和 MyBatis 映射。"""

from collections import Counter
import json
from pathlib import Path
import re
from xml.etree import ElementTree

import yaml

from .checks import finding
from .config import inside
from .process import execute
from .tasks import CheckError, selected_files


def service_names(root, config, issues):
    """读取单文档 Spring YAML 中的应用名和 Nacos 服务名。

    Args:
        root: 工程根目录。
        config: 服务源码目录到 YAML 路径的映射。
        issues: 收集服务名冲突。
    """
    names = {}
    for folder, path in config.items():
        base = inside(root, folder)
        if not base.is_dir():
            raise CheckError(f"服务目录无效 {folder}")
        spring = yaml.safe_load(inside(root, path).read_text())["spring"]
        name = spring["application"]["name"]
        discovery = spring.get("cloud", {}).get("nacos", {}).get("discovery", {})
        actual = discovery.get("service", name)
        if actual == "${spring.application.name}":
            actual = name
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


def spring(root, files, options, output):
    """通过 JDK 索引检查显式服务边界内的静态映射。

    Args:
        root: 被检查的工程根目录。
        files: 扫描得到的源码及语言。
        options: 服务清单、语法版本及文件范围。
        output: 本次证据和索引目录。
    """
    contract = json.loads(inside(root, options["contract"]).read_text())
    if (
        set(contract) - {"services", "gateway", "mappers", "require_permissions"}
        or type(contract.get("require_permissions", False)) is not bool
    ):
        raise CheckError("服务清单字段无效")
    issues = []
    services = service_names(root, contract["services"], issues)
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
            str(Path(__file__).with_name("SpringIndex.java")),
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
            if verb == "*":
                raise CheckError(f"{file}:{line} 需要明确 HTTP 方法")
            signature = sorted(filter(None, params.split(";")))
            if kind == "client":
                clients.append((file, line, (service, verb, url), signature))
                continue
            owners = [
                name
                for folder, name in services.items()
                if Path(path).is_relative_to(folder)
            ]
            if len(owners) != 1:
                raise CheckError(f"无法唯一确定服务 {file}")
            key = (owners[0], verb, url)
            if key in endpoints:
                issues.append(
                    finding(file, line, "SPRING-DUPLICATE", f"重复映射 {key}")
                )
            endpoints[key] = signature
            if contract.get("require_permissions") and guarded != "true":
                issues.append(
                    finding(
                        file,
                        line,
                        "RUOYI-PERMISSION",
                        "缺少 RequiresPermissions 或 InnerAuth 声明",
                    )
                )
        else:
            raise CheckError("未知 Spring 索引记录")
    if sorted(seen) != sorted(selected) or not (
        clients or endpoints or mapped or issues
    ):
        raise CheckError("Spring 索引不完整或未发现可检查声明")
    for file, line, key, signature in clients:
        if endpoints.get(key) != signature:
            issues.append(
                finding(file, line, "FEIGN-CONTRACT", f"服务映射或绑定参数不一致 {key}")
            )
    if "gateway" in contract:
        path = contract["gateway"]
        routes = yaml.safe_load(inside(root, path).read_text())["spring"]["cloud"][
            "gateway"
        ]["routes"]
        if not routes:
            raise CheckError("网关路由为空")
        for route in routes:
            uri = route["uri"]
            if not uri.startswith("lb://") or uri[5:] not in services.values():
                issues.append(
                    finding(path, 1, "GATEWAY-SERVICE", f"未匹配已登记服务 {uri}")
                )
    return dict(
        result,
        status="fail" if issues else "pass",
        findings=issues,
        report=str(index),
        endpoints=[
            dict(service=k[0], verb=k[1], path=k[2], params=v)
            for k, v in endpoints.items()
        ],
        scope=f"Controller 映射 {len(endpoints)}，Feign 方法 {len(clients)}，Mapper 方法 {mapped}。仅核对静态声明。",
    )
