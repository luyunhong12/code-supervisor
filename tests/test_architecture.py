"""模块登记、默认拒绝边界和真实静态导入反例测试。"""

import json
import os
from pathlib import Path

import pytest

from code_supervisor.architecture import load_architecture, architecture_findings
from code_supervisor.frontend_quality import dependencies
from code_supervisor.tasks import CheckError


def policy():
    """提供带 UI→领域单向依赖的最小规范。"""
    return dict(
        version=1,
        layers=[
            dict(id="ui", description="页面", allow=["domain"], external=[]),
            dict(id="domain", description="纯规则", allow=[], external=[]),
        ],
        modules=[
            dict(path="ui.mjs", layer="ui", responsibility="页面入口"),
            dict(path="domain.mjs", layer="domain", responsibility="业务规则"),
        ],
    )


def graph(source, target, **extra):
    """构造单条依赖边。

    Args:
        source: 来源模块。
        target: 目标模块。
        extra: 工具的依赖元信息。
    """
    return {
        "modules": [
            {
                "source": source,
                "dependencies": [dict(module=target, resolved=target, **extra)],
            }
        ]
    }


@pytest.mark.parametrize(
    "mode", ["forward", "reverse", "node", "package", "unknown-target"]
)
def test_edges(tmp_path, mode):
    """只放行正向依赖；Node、npm、反向和未知目标默认拒绝。

    Args:
        tmp_path: 工程根。
        mode: 依赖场景。
    """
    cases = {
        "forward": graph("ui.mjs", "domain.mjs"),
        "reverse": graph("domain.mjs", "ui.mjs"),
        "node": graph("ui.mjs", "fs", coreModule=True),
        "package": graph(
            "ui.mjs", "node_modules/pkg/index.js", dependencyTypes=["npm"]
        ),
        "unknown-target": graph("ui.mjs", "outside.mjs"),
    }
    issues, evidence = architecture_findings(
        tmp_path, ["ui.mjs", "domain.mjs"], cases[mode], policy()
    )
    assert bool(issues) == (mode != "forward")
    assert evidence["edges"][0]["allowed"] == (mode == "forward")


def test_node_prefix_cannot_bypass(tmp_path):
    """内置模块加不加 node: 都使用同一允许列表。

    Args:
        tmp_path: 工程根。
    """
    spec = policy()
    spec["layers"][0]["external"] = ["node:fs"]
    for name in ["fs", "node:fs"]:
        issues, _ = architecture_findings(
            tmp_path,
            ["ui.mjs", "domain.mjs"],
            graph("ui.mjs", name, coreModule=True),
            spec,
        )
        assert not issues


def test_unclassified_and_unscanned(tmp_path):
    """新增未登记文件及通过排除藏起已登记文件均不能通过。

    Args:
        tmp_path: 工程根。
    """
    issues, _ = architecture_findings(
        tmp_path, ["ui.mjs", "new.mjs"], {"modules": []}, policy()
    )
    assert {i["rule"] for i in issues} == {"ARCH-UNCLASSIFIED", "ARCH-UNSCANNED"}


@pytest.mark.parametrize(
    "mode",
    [
        "duplicate",
        "unknown-layer",
        "unknown-allow",
        "traversal",
        "bad-version",
        "empty-responsibility",
    ],
)
def test_invalid_policy(tmp_path, mode):
    """模糊或无效分类规则不能进入执行阶段。

    Args:
        tmp_path: 工程根。
        mode: 错误类型。
    """
    spec = policy()
    if mode == "duplicate":
        spec["modules"].append(spec["modules"][0])
    elif mode == "unknown-layer":
        spec["modules"][0]["layer"] = "missing"
    elif mode == "unknown-allow":
        spec["layers"][0]["allow"] = ["missing"]
    elif mode == "traversal":
        spec["modules"][0]["path"] = "../outside.mjs"
    elif mode == "bad-version":
        spec["version"] = True
    else:
        spec["modules"][0]["responsibility"] = ""
    (tmp_path / "arch.json").write_text(json.dumps(spec))
    with pytest.raises(CheckError):
        load_architecture(tmp_path, "arch.json")


def test_subselection_cannot_bypass(tmp_path):
    """架构模式不允许只选文件子集后报告整体通过。

    Args:
        tmp_path: 工程根。
    """
    with pytest.raises(CheckError, match="缩小"):
        dependencies(
            tmp_path,
            {"ui.mjs": "javascript", "domain.mjs": "javascript"},
            {"architecture": "arch.json", "files": ["ui.mjs"]},
            tmp_path,
        )


@pytest.fixture
def real_project(tmp_path):
    """使用真实 dependency-cruiser 验证语法级导入和转发。

    Args:
        tmp_path: 临时目录。
    """
    modules = Path(
        os.environ.get(
            "FRONTEND_NODE_MODULES",
            str(
                Path(__file__).resolve().parents[1]
                / "examples/frontend-demo/node_modules"
            ),
        )
    )
    if not (modules / "dependency-cruiser").exists():
        if os.environ.get("SUPERVISOR_REQUIRE_FRONTEND") == "1":
            pytest.fail("前端 CI 依赖缺失，禁止跳过真实工具检查")
        pytest.skip("先安装前端示例依赖或设置 FRONTEND_NODE_MODULES")
    (tmp_path / "node_modules").symlink_to(modules, target_is_directory=True)
    (tmp_path / "package.json").write_text('{"type":"module"}')
    (tmp_path / "ui.mjs").write_text(
        'import { value } from "./domain.mjs"; export const title = value;'
    )
    (tmp_path / "domain.mjs").write_text("export const value = 1;")
    (tmp_path / "arch.json").write_text(json.dumps(policy()))
    (tmp_path / "out").mkdir()
    return tmp_path


@pytest.mark.parametrize(
    "mode", ["valid", "reexport", "dynamic", "browser-node", "npm", "new-file"]
)
def test_real_rules(real_project, mode):
    """真实解析器不能绕过静态、转导出、字面量动态导入和外部依赖规则。

    Args:
        real_project: 带真实依赖的临时工程。
        mode: 待验证的违规模式。
    """
    root = real_project
    files = {"ui.mjs": "javascript", "domain.mjs": "javascript"}
    if mode == "reexport":
        (root / "domain.mjs").write_text('export { title as value } from "./ui.mjs";')
    elif mode == "dynamic":
        (root / "domain.mjs").write_text('export const value = import("./ui.mjs");')
    elif mode == "browser-node":
        (root / "ui.mjs").write_text('import fs from "fs"; export const title=fs;')
    elif mode == "npm":
        (root / "ui.mjs").write_text(
            'import globals from "globals"; export const title=globals;'
        )
    elif mode == "new-file":
        (root / "new.mjs").write_text("export const newValue=1;")
        files["new.mjs"] = "javascript"
    result = dependencies(root, files, {"architecture": "arch.json"}, root / "out")
    assert result["status"] == ("pass" if mode == "valid" else "fail"), result
    if mode != "valid":
        assert any(i["rule"].startswith("ARCH-") for i in result["findings"])
    assert (root / "out/architecture.json").is_file()


def test_same_layer_not_implicitly_allowed(tmp_path):
    """同层仓库也不能隐式获得横向依赖许可。

    Args:
        tmp_path: 工程根。
    """
    spec = policy()
    spec["modules"][0]["layer"] = "domain"
    issues, _ = architecture_findings(
        tmp_path, ["ui.mjs", "domain.mjs"], graph("ui.mjs", "domain.mjs"), spec
    )
    assert issues[0]["rule"] == "ARCH-BOUNDARY"


def test_policy_change_invalidates_evidence(tmp_path, monkeypatch):
    """检查中途改规范不能生成混合快照的通过报告。

    Args:
        tmp_path: 工程根。
        monkeypatch: 替换外部工具。
    """
    from code_supervisor import frontend_quality

    path = tmp_path / "arch.json"
    path.write_text(json.dumps(policy()))
    monkeypatch.setattr(frontend_quality, "binary", fake_binary)

    def run(argv, root, log, timeout):
        """写入完整图并模拟规范变更。

        Args:
            argv: 工具参数。
            root: 工程目录。
            log: 日志路径。
            timeout: 超时秒数。
        """
        path.write_text(json.dumps(policy()) + "\n")
        (tmp_path / "dependencies.json").write_text(
            json.dumps(
                {
                    "modules": [
                        {"source": n, "dependencies": []}
                        for n in ["ui.mjs", "domain.mjs"]
                    ],
                    "summary": {"violations": []},
                }
            )
        )
        return {"status": "pass"}

    monkeypatch.setattr(frontend_quality, "execute", run)
    with pytest.raises(CheckError, match="发生变化"):
        dependencies(
            tmp_path,
            {"ui.mjs": "javascript", "domain.mjs": "javascript"},
            {"architecture": "arch.json"},
            tmp_path,
        )


def fake_binary(*args):
    """提供固定假工具入口供报告契约测试使用。

    Args:
        args: 被替代工具定位器的参数。
    """
    return ["fake-tool"]
