"""架构规则的集成测试、边界验证和诊断证据。"""

import json
from pathlib import Path

import pytest

from code_supervisor import architecture
from code_supervisor.tasks import CheckError


def minimal_policy():
    """创建最小的有效模块登记。"""
    return dict(
        version=1,
        layers=[dict(id="base", description="基础层", allow=[], external=[])],
        modules=[dict(path="a.js", layer="base", responsibility="领域逻辑")],
    )


@pytest.mark.parametrize(
    "case",
    [
        "root",
        "layers-type",
        "layers-empty",
        "modules-type",
        "modules-empty",
        "layer-type",
        "layer-keys",
        "id-type",
        "id-empty",
        "allow-type",
        "allow-number",
        "allow-empty",
        "module-type",
        "module-keys",
        "module-empty",
        "backslash",
        "normalized",
        "duplicate",
        "unknown-layer",
    ],
)
def test_architecture_schema_boundary(tmp_path, case):
    """架构数据格式错误不能降格成一般异常或悄然接受。

    Args:
        tmp_path: 独立工程目录。
        case: 要验证的边界情形。
    """
    data = minimal_policy()
    if case == "root":
        data = []
    elif case == "layers-type":
        data["layers"] = "x"
    elif case == "layers-empty":
        data["layers"] = []
    elif case == "modules-type":
        data["modules"] = "x"
    elif case == "modules-empty":
        data["modules"] = []
    elif case == "layer-type":
        data["layers"] = [None]
    elif case == "layer-keys":
        data["layers"][0]["extra"] = 1
    elif case == "id-type":
        data["layers"][0]["id"] = 1
    elif case == "id-empty":
        data["layers"][0]["id"] = " "
    elif case == "allow-type":
        data["layers"][0]["allow"] = "base"
    elif case == "allow-number":
        data["layers"][0]["allow"] = [1]
    elif case == "allow-empty":
        data["layers"][0]["allow"] = [""]
    elif case == "module-type":
        data["modules"] = [None]
    elif case == "module-keys":
        data["modules"][0]["extra"] = 1
    elif case == "module-empty":
        data["modules"][0]["responsibility"] = " "
    elif case == "backslash":
        data["modules"][0]["path"] = "a\\b.js"
    elif case == "normalized":
        data["modules"][0]["path"] = "./a.js"
    elif case == "duplicate":
        data["modules"] *= 2
    elif case == "unknown-layer":
        data["modules"][0]["layer"] = "unknown"
    (tmp_path / "arch.json").write_text(json.dumps(data))
    with pytest.raises(CheckError):
        architecture.load_architecture(tmp_path, "arch.json")


@pytest.mark.parametrize(
    "case",
    [
        "unclassified",
        "unscanned",
        "npm",
        "node-modules",
        "unresolved",
        "unregistered-target",
    ],
)
def test_architecture_diagnostic_evidence(tmp_path, case):
    """模块分类和单条边都保留首行位置及未登记目标信息。

    Args:
        tmp_path: 独立工程目录。
        case: 要验证的边界情形。
    """
    spec = minimal_policy()
    names = ["a.js"]
    dep = dict(module="pkg", resolved="vendor/pkg.js")
    nodes = []
    if case == "unclassified":
        names.append("b.js")
    elif case == "unscanned":
        spec["modules"].append(
            dict(path="b.js", layer="base", responsibility="另一模块")
        )
    else:
        if case == "npm":
            dep["dependencyTypes"] = ["npm"]
        if case == "node-modules":
            dep["resolved"] = "node_modules/pkg/index.js"
        if case == "unresolved":
            dep["couldNotResolve"] = True
        if case == "unregistered-target":
            dep.update(module="./b.js", resolved="b.js")
        nodes = [dict(source="a.js", dependencies=[dep])]
    issues, evidence = architecture.architecture_findings(
        tmp_path, names, dict(modules=nodes), spec
    )
    assert issues and all(item["line"] == 1 for item in issues)
    if case == "unregistered-target":
        assert "未登记模块" in issues[0]["message"]
    elif case in {"npm", "node-modules", "unresolved"}:
        assert (
            issues[0]["rule"] == "ARCH-EXTERNAL"
            and evidence["edges"][0]["target"] == "pkg"
        )


@pytest.mark.parametrize(
    "case",
    [
        "extra-root",
        "layers-empty",
        "modules-object",
        "external-type",
        "external-empty",
        "external-duplicate",
    ],
)
def test_architecture_reports_first_invalid_boundary(tmp_path, case):
    """层级格式错误应给出正确边界诊断，不能依靠后续随机异常拒绝。

    Args:
        tmp_path: 独立工程目录。
        case: 要验证的边界情形。
    """
    data = minimal_policy()
    if case == "extra-root":
        data["extra"] = 0
    if case == "layers-empty":
        data["layers"] = []
    if case == "modules-object":
        data["modules"] = {"path": "a.js"}
    if case == "external-type":
        data["layers"][0]["external"] = [1]
    if case == "external-empty":
        data["layers"][0]["external"] = [""]
    if case == "external-duplicate":
        data["layers"][0]["external"] = ["pkg", "pkg"]
    (tmp_path / "arch.json").write_text(json.dumps(data))
    message = (
        "architecture 须包含"
        if case == "extra-root"
        else "非空数组" if case in {"layers-empty", "modules-object"} else "字符串数组"
    )
    with pytest.raises(CheckError, match=message):
        architecture.load_architecture(tmp_path, "arch.json")
