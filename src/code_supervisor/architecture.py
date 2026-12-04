"""校验前端模块登记表和默认拒绝的层间依赖，不把现有依赖自动当作合法。"""

import fnmatch
import hashlib
import json
from pathlib import PurePosixPath

from .checks import finding
from .config import inside
from .tasks import CheckError


def load_architecture(root, name):
    """读取并严格验证模块登记表，返回规范及内容哈希。

    Args:
        root: 已解析的工程根目录。
        name: 工程内 JSON 规范路径。
    """
    path = inside(root, name)
    data = path.read_bytes()
    policy = json.loads(data)
    if (
        not isinstance(policy, dict)
        or set(policy) != {"version", "layers", "modules"}
        or type(policy["version"]) is not int
        or policy["version"] != 1
    ):
        raise CheckError("architecture 须包含 version=1、layers、modules")
    layers, modules = policy["layers"], policy["modules"]
    if (
        not isinstance(layers, list)
        or not layers
        or not isinstance(modules, list)
        or not modules
    ):
        raise CheckError("architecture.layers/modules 必须是非空数组")
    ids = set()
    for layer in layers:
        if not isinstance(layer, dict) or set(layer) != {
            "id",
            "description",
            "allow",
            "external",
        }:
            raise CheckError("层定义须包含 id/description/allow/external")
        for key in ("id", "description"):
            if not isinstance(layer[key], str) or not layer[key].strip():
                raise CheckError("层标识及职责必须为非空文本")
        if layer["id"] in ids:
            raise CheckError("架构层标识重复")
        ids.add(layer["id"])
        for key in ("allow", "external"):
            if (
                not isinstance(layer[key], list)
                or any(not isinstance(v, str) or not v for v in layer[key])
                or len(layer[key]) != len(set(layer[key]))
            ):
                raise CheckError("allow/external 须为不重复的字符串数组")
    if any(set(layer["allow"]) - ids for layer in layers):
        raise CheckError("allow 引用了不存在的架构层")
    paths = set()
    for module in modules:
        if not isinstance(module, dict) or set(module) != {
            "path",
            "layer",
            "responsibility",
        }:
            raise CheckError("模块须包含 path/layer/responsibility")
        if any(not isinstance(module[k], str) or not module[k].strip() for k in module):
            raise CheckError("模块路径、分类、职责必须为非空文本")
        value = module["path"]
        if (
            value.startswith("/")
            or "\\" in value
            or ".." in PurePosixPath(value).parts
            or PurePosixPath(value).as_posix() != value
        ):
            raise CheckError("模块必须使用规范的工程内 POSIX 相对路径")
        inside(root, value)
        if value in paths or module["layer"] not in ids:
            raise CheckError("模块重复登记或引用不存在的层")
        paths.add(value)
    return policy, hashlib.sha256(data).hexdigest()


def architecture_findings(root, names, graph, policy):
    """验证完整登记和每条直接导入边，返回诊断与可复核的分类证据。

    Args:
        root: 工程根目录。
        names: 本次完整前端扫描范围。
        graph: dependency-cruiser 生成的 JSON 依赖图。
        policy: 已验证的分层规范。
    """
    modules = {m["path"]: m for m in policy["modules"]}
    layers = {layer["id"]: layer for layer in policy["layers"]}
    issues, edges = [], []
    for name in sorted(set(names) - set(modules)):
        issues.append(finding(name, 1, "ARCH-UNCLASSIFIED", "源码未登记模块分类和职责"))
    for name in sorted(set(modules) - set(names)):
        issues.append(
            finding(
                name,
                1,
                "ARCH-UNSCANNED",
                "已登记模块不存在或未进入扫描范围，不能静默漏检",
            )
        )
    for node in graph["modules"]:
        source = node["source"]
        if source not in names or source not in modules:
            continue
        layer = layers[modules[source]["layer"]]
        for dependency in node["dependencies"]:
            target = dependency["resolved"]
            if dependency.get("coreModule"):
                external = "node:" + dependency["module"].removeprefix("node:")
            elif (
                any(t.startswith("npm") for t in dependency.get("dependencyTypes", []))
                or "node_modules" in PurePosixPath(target).parts
                or dependency.get("couldNotResolve")
            ):
                external = dependency["module"]
            else:
                external = None
            if external is not None:
                allowed = any(
                    fnmatch.fnmatchcase(external, pattern)
                    for pattern in layer["external"]
                )
                target_layer = "external"
                target = external
            else:
                target = inside(root, target).relative_to(root).as_posix()
                target_layer = modules.get(target, {}).get("layer")
                allowed = target_layer in layer["allow"]
            edges.append(
                dict(
                    source=source,
                    source_layer=layer["id"],
                    target=target,
                    target_layer=target_layer,
                    allowed=allowed,
                )
            )
            if not allowed:
                issues.append(
                    finding(
                        source,
                        1,
                        "ARCH-EXTERNAL" if external is not None else "ARCH-BOUNDARY",
                        f"{layer['id']} 不允许依赖 {target_layer or '未登记模块'}：{target}",
                    )
                )
    return issues, dict(
        modules=policy["modules"],
        layers=policy["layers"],
        edges=edges,
        classified_count=len(set(names) & set(modules)),
        scanned_count=len(names),
    )
