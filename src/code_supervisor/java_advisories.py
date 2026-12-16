"""通过 Maven 解析依赖树，仅查询已授权公开的包坐标。"""

import json
from urllib.request import Request, urlopen

from .checks import finding
from .java_quality import production_modules
from .java_testing import run_maven
from .tasks import CheckError, save


def dependencies(tree, public_groups):
    """递归读取子依赖，包括测试与传递依赖，排除根项目本身。

    Args:
        tree: dependency:tree 的 JSON 节点。
        public_groups: 用户授权发送至 OSV 的精确 groupId 集合。
    """
    if not isinstance(tree, dict) or not isinstance(tree.get("children", []), list):
        raise CheckError("依赖树节点无效")
    for child in tree.get("children", []):
        group, artifact, version = (
            child[key] for key in ("groupId", "artifactId", "version")
        )
        if not all(
            isinstance(v, str) and v.strip() for v in (group, artifact, version)
        ):
            raise CheckError("依赖坐标不完整")
        if group not in public_groups:
            raise CheckError(f"未授权查询分组 {group}，未发送本次依赖清单")
        yield f"{group}:{artifact}", version
        yield from dependencies(child, public_groups)


def query_osv(packages, timeout):
    """向固定的 OSV 批量接口提交包名和版本，校验结果完整性。

    Args:
        packages: 按顺序排列的包名及版本。
        timeout: 单次查询超时秒数。
    """
    data = dict(
        queries=[
            dict(package=dict(ecosystem="Maven", name=name), version=version)
            for name, version in packages
        ]
    )
    request = Request(
        "https://api.osv.dev/v1/querybatch",
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=timeout) as response:
        rows = json.load(response)["results"]
    if not isinstance(rows, list) or len(rows) != len(packages):
        raise CheckError("OSV 响应数量不符")
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) - {"vulns"}
            or not isinstance(row.get("vulns", []), list)
        ):
            raise CheckError("OSV 响应不完整或存在未读取的分页")
        for item in row.get("vulns", []):
            if not isinstance(item.get("id"), str) or not item["id"]:
                raise CheckError("OSV 缺少公告编号")
    return rows


def vulnerabilities(root, files, options, output):
    """收集生产模块的完整依赖坐标，在所有分组均获授权后分批查询。

    Args:
        root: 工程根目录。
        files: 已选定源码。
        options: 构建输入、超时及可公开查询的分组。
        output: 本轮独立构建及查询证据目录。
    """
    modules = production_modules(root, files, options)
    work, result = run_maven(
        root,
        options,
        output,
        [
            "org.apache.maven.plugins:maven-dependency-plugin:3.8.1:tree",
            "-DoutputType=json",
            "-DoutputFile=target/supervisor-tree.json",
        ],
    )
    if result["status"] != "pass":
        return result
    locations = {}
    for module in modules:
        path = work / module / "target/supervisor-tree.json"
        tree = json.loads(path.read_text(encoding="utf-8"))
        if not tree.get("artifactId"):
            raise CheckError("Maven 缺少根模块信息")
        for package in dependencies(tree, options["public_groups"]):
            locations.setdefault(package, set()).add(str(module / "pom.xml"))
    packages = sorted(locations)
    if not packages:
        raise CheckError("没有可核对的依赖坐标")
    issues = []
    evidence = []
    for start in range(0, len(packages), 100):
        batch = packages[start : start + 100]
        rows = query_osv(batch, min(30, options.get("timeout", 30)))
        for package, row in zip(batch, rows, strict=True):
            evidence.append(dict(package=package, response=row))
            for item in row.get("vulns", []):
                for pom in sorted(locations[package]):
                    issues.append(
                        finding(
                            pom,
                            1,
                            "MAVEN-ADVISORY",
                            f"{package[0]} {package[1]} 命中 OSV 公告 {item['id']}",
                        )
                    )
    return dict(
        result,
        status="fail" if issues else "pass",
        findings=issues,
        report=save(output, "osv", evidence),
        scope=f"本次 OSV 查询覆盖 {len(packages)} 个 Maven 包版本，含传递及测试依赖。",
    )
