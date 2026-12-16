"""前端质量门禁的范围、失败语义与无效证据回归测试。"""

import json
import os
from pathlib import Path

import pytest

from code_supervisor import frontend_quality as quality
from code_supervisor.adapters import advanced_checks, validate_settings
from code_supervisor.tasks import CheckError


@pytest.mark.parametrize(
    "name,options",
    [
        ("js-complexity", {"complexity": 0}),
        ("js-complexity", {"max_depth": True}),
        ("js-complexity", {"max_lines": 1.5}),
        ("js-duplicates", {"maximum": 101}),
        ("js-coverage", {"branches": float("nan")}),
        ("js-coverage", {"runner": "unknown"}),
        ("js-mutation", {"runner": "c8"}),
        ("js-vulnerabilities", {"severity": "severe"}),
        ("js-types", {"config": False}),
    ],
)
def test_invalid_settings(name, options):
    """无效门槛和 runner 在执行工具前拒绝。

    Args:
        name: 检查器名称。
        options: 无效设置。
    """
    with pytest.raises(ValueError):
        validate_settings({name: options})


def test_zero_percentage_is_explicit():
    """百分比允许显式零值，不把零误解释为默认值。"""
    validate_settings({"js-duplicates": {"maximum": 0}, "js-coverage": {"lines": 0}})


@pytest.mark.parametrize(
    "name",
    [
        "js-complexity",
        "js-duplicates",
        "js-coverage",
        "js-types",
        "js-dependencies",
        "js-vulnerabilities",
        "js-mutation",
    ],
)
def test_execution_gate(tmp_path, name):
    """所有 Node 工具或网络操作都遵守执行开关。

    Args:
        tmp_path: 独立目录。
        name: 检查器名称。
    """
    result = advanced_checks(
        tmp_path, {"checks": [name]}, {"a.js": "javascript"}, tmp_path, "deep", False
    )
    assert result[0]["status"] == "not-run"


@pytest.fixture
def project(tmp_path, monkeypatch):
    """准备最小源码，避免单元测试真实下载或运行工具。

    Args:
        tmp_path: 独立目录。
        monkeypatch: pytest 替换接口。
    """
    (tmp_path / "a.js").write_text("export const value = 1;\n")
    (tmp_path / "package-lock.json").write_text("{}")
    monkeypatch.setattr(quality, "binary", fake_binary)
    return tmp_path


def counts(pct):
    """构造含真实整数计数的四项覆盖率。

    Args:
        pct: 覆盖计数，分母固定为一百。
    """
    return {
        key: {"total": 100, "covered": pct, "pct": pct}
        for key in ["lines", "branches", "functions", "statements"]
    }


@pytest.mark.parametrize(
    "mode", ["missing", "low", "zero", "test-failure", "bad-count"]
)
def test_coverage_integrity(project, monkeypatch, mode):
    """不接受漏扫、空报告、伪造百分比或失败基线。

    Args:
        project: 临时工程。
        monkeypatch: pytest 替换接口。
        mode: 工具报告场景。
    """

    def run(argv, root, log, timeout):
        """写入模拟工具报告。

        Args:
            argv: 工具参数。
            root: 工作目录。
            log: 日志路径。
            timeout: 时间限制。
        """
        folder = project / "coverage"
        folder.mkdir()
        row = counts(10)
        if mode == "zero":
            row = {key: {"total": 0, "covered": 0} for key in row}
        if mode == "bad-count":
            row["lines"]["covered"] = -1
        data = {"total": counts(100)}
        if mode != "missing":
            data[str(project / "a.js")] = row
        (folder / "coverage-summary.json").write_text(json.dumps(data))
        return {"status": "fail" if mode == "test-failure" else "pass"}

    monkeypatch.setattr(quality, "execute", run)
    if mode in {"missing", "zero", "bad-count"}:
        with pytest.raises(CheckError):
            quality.coverage(
                project, {"a.js": "javascript"}, {"argv": ["npm", "test"]}, project
            )
    else:
        result = quality.coverage(
            project, {"a.js": "javascript"}, {"argv": ["npm", "test"]}, project
        )
        assert result["status"] == ("error" if mode == "test-failure" else "fail")
        if mode == "low":
            assert result["metrics"]["lines"]["pct"] == 10


@pytest.mark.parametrize("mode", ["missing", "parse", "high", "clean"])
def test_complexity_scope(project, monkeypatch, mode):
    """逐文件复杂度报告必须覆盖原始范围。

    Args:
        project: 临时工程。
        monkeypatch: pytest 替换接口。
        mode: 模拟场景。
    """

    def run(argv, root, log, timeout):
        """写入 ESLint 诊断。

        Args:
            argv: 工具命令。
            root: 工作目录。
            log: 日志路径。
            timeout: 时间限制。
        """
        records = [{"file": "a.js", "messages": []}]
        if mode == "missing":
            records = []
        elif mode == "parse":
            records[0]["error"] = "syntax error"
        elif mode == "high":
            records[0]["messages"] = [
                {"ruleId": "complexity", "line": 1, "message": "too complex"}
            ]
        Path(argv[-1]).write_text(json.dumps(records))
        return {"status": "pass"}

    monkeypatch.setattr(quality, "execute", run)
    if mode == "missing":
        with pytest.raises(CheckError):
            quality.complexity(project, {"a.js": "javascript"}, {}, project)
    else:
        result = quality.complexity(project, {"a.js": "javascript"}, {}, project)
        assert (
            result["status"]
            == {"parse": "error", "high": "fail", "clean": "pass"}[mode]
        )


@pytest.mark.parametrize(
    "mode",
    [
        "api-error",
        "unknown-level",
        "below-threshold",
        "vulnerable",
        "dns",
        "malformed",
        "array",
    ],
)
def test_audit_report(project, monkeypatch, mode):
    """区分 npm 服务异常与未达到指定门槛的漏洞。

    Args:
        project: 临时工程。
        monkeypatch: pytest 替换接口。
        mode: 模拟审计结果。
    """

    def run(argv, root, log, timeout):
        """写入审计响应。

        Args:
            argv: 审计命令。
            root: 工程目录。
            log: JSON 输出路径。
            timeout: 超时。
        """
        data = {
            "auditReportVersion": 2,
            "metadata": {},
            "vulnerabilities": {
                "dep": {
                    "severity": (
                        "low"
                        if mode == "below-threshold"
                        else "unknown" if mode == "unknown-level" else "high"
                    ),
                    "range": "<1",
                }
            },
        }
        if mode in {"dns", "malformed", "array"}:
            log.write_text(
                {
                    "dns": "npm warn getaddrinfo EAI_AGAIN registry.example",
                    "malformed": "bad input",
                    "array": "[]",
                }[mode]
            )
            return {"status": "fail", "returncode": 1}
        if mode == "api-error":
            data["error"] = {"message": "registry unavailable"}
        log.write_text(json.dumps(data))
        return {"status": "fail", "returncode": 1}

    monkeypatch.setattr(quality, "execute", run)
    if mode in {"dns", "malformed", "array"}:
        with pytest.raises(
            CheckError,
            match={"dns": "DNS", "malformed": "有效 JSON", "array": "报告异常"}[mode],
        ):
            quality.vulnerabilities(project, {}, {}, project)
    elif mode in {"api-error", "unknown-level"}:
        with pytest.raises(CheckError):
            quality.vulnerabilities(project, {}, {}, project)
    else:
        assert quality.vulnerabilities(project, {}, {}, project)["status"] == (
            "pass" if mode == "below-threshold" else "fail"
        )


@pytest.mark.parametrize(
    "status", ["Survived", "NoCoverage", "Killed", "RuntimeError", "Ignored"]
)
def test_mutation_gate(project, monkeypatch, status):
    """存活和未覆盖降低变异分数，执行错误与忽略不能伪装成合格。

    Args:
        project: 临时工程。
        monkeypatch: pytest 替换接口。
        status: Stryker 单个变异的状态。
    """

    def run(argv, root, log, timeout):
        """生成与源码一致的变异证据。

        Args:
            argv: 工具命令。
            root: 副本目录。
            log: 日志路径。
            timeout: 超时。
        """
        data = {
            "files": {
                "a.js": {
                    "source": (project / "a.js").read_text(),
                    "mutants": [
                        {
                            "status": status,
                            "mutatorName": "StringLiteral",
                            "location": {"start": {"line": 1}},
                        }
                    ],
                }
            }
        }
        (project / "mutation.json").write_text(json.dumps(data))
        return {"status": "pass"}

    monkeypatch.setattr(quality, "execute", run)
    options = {"inputs": ["a.js"], "argv": ["node", "test.js"]}
    if status in {"RuntimeError", "Ignored"}:
        with pytest.raises(CheckError):
            quality.mutation(project, {"a.js": "javascript"}, options, project)
    else:
        result = quality.mutation(project, {"a.js": "javascript"}, options, project)
        assert result["status"] == ("pass" if status == "Killed" else "fail")
        assert (project / "a.js").read_text() == "export const value = 1;\n"


@pytest.fixture
def node_project(tmp_path):
    """为真实工具反例测试复用锁定依赖，未安装时明确跳过。

    Args:
        tmp_path: 隔离工程目录。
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
        pytest.skip("请先在 examples/frontend-demo 执行 npm ci --ignore-scripts")
    (tmp_path / "node_modules").symlink_to(modules, target_is_directory=True)
    (tmp_path / "package.json").write_text('{"type":"module"}')
    (tmp_path / "out").mkdir()
    return tmp_path


def test_real_complexity(node_project):
    """真实 ESLint 必须检出超出门槛的控制流。

    Args:
        node_project: 具备本地工具的工程。
    """
    (node_project / "a.js").write_text(
        "export function choose(a,b) { if (a) return 1; if (b) return 2; return 0; }"
    )
    result = quality.complexity(
        node_project, {"a.js": "javascript"}, {"complexity": 1}, node_project / "out"
    )
    assert result["status"] == "fail"
    assert any(f["rule"] == "complexity" for f in result["findings"])


def test_real_duplicates(node_project):
    """两个完整重复函数必须成为重复候选。

    Args:
        node_project: 具备本地工具的工程。
    """
    text = "export function sum(values) {\n let total = 0;\n for (const value of values) {\n total += value;\n }\n return total;\n}\n"
    for name in ["a.js", "b.js"]:
        (node_project / name).write_text(text)
    result = quality.duplicates(
        node_project,
        {"a.js": "javascript", "b.js": "javascript"},
        {"minimum": 1, "min_lines": 2, "min_tokens": 10, "maximum": 0},
        node_project / "out",
    )
    assert result["status"] == "fail"
    assert result["findings"]


def test_duplicates_scans_large_selected_sources(node_project):
    """超过默认行数和字节上限的已选文件仍参与重复检测。

    Args:
        node_project: 具备本地工具的工程。
    """
    source = "// " + "边界" * 20000 + "\n" + "\n" * 1100
    source += "export function sum(values) {\n let total = 0;\n for (const value of values) {\n total += value;\n }\n return total;\n}\n"
    for name in ["large.js", "copy.js"]:
        (node_project / name).write_text(source)
    result = quality.duplicates(
        node_project,
        {"large.js": "javascript", "copy.js": "javascript"},
        {"min_lines": 2, "min_tokens": 10, "maximum": 0},
        node_project / "out",
    )
    assert result["status"] == "fail"
    assert result["findings"]


def test_real_cycle(node_project):
    """真实依赖图应检出循环引用。

    Args:
        node_project: 具备本地工具的工程。
    """
    (node_project / "a.js").write_text('import "./b.js"; export const a=1;')
    (node_project / "b.js").write_text('import "./a.js"; export const b=1;')
    result = quality.dependencies(
        node_project,
        {"a.js": "javascript", "b.js": "javascript"},
        {},
        node_project / "out",
    )
    assert result["status"] == "fail"
    assert any("no-circular" in f["message"] for f in result["findings"])


def test_real_type_error(node_project):
    """checkJs 应报告实际的 JSDoc 类型赋值冲突。

    Args:
        node_project: 具备本地工具的工程。
    """
    (node_project / "a.js").write_text(
        '/** @type {number} */\nexport const count = "bad";'
    )
    result = quality.types(
        node_project, {"a.js": "javascript"}, {}, node_project / "out"
    )
    assert result["status"] == "fail"
    assert any(f["rule"] == "TS2322" for f in result["findings"])


def test_real_unimported_coverage(node_project):
    """从未导入的生产文件也必须进入覆盖率分母。

    Args:
        node_project: 具备本地工具的工程。
    """
    (node_project / "a.mjs").write_text("export const a = 1;\n")
    (node_project / "b.mjs").write_text("export function unused() { return 2; }\n")
    (node_project / "test.mjs").write_text(
        'import assert from "node:assert/strict"; import {a} from "./a.mjs"; assert.equal(a,1);'
    )
    result = quality.coverage(
        node_project,
        {"a.mjs": "javascript", "b.mjs": "javascript"},
        {"argv": ["node", "test.mjs"]},
        node_project / "out",
    )
    assert result["status"] == "fail"
    assert any(f["file"] == "b.mjs" for f in result["findings"])


def test_real_mutation(node_project):
    """断言应杀死真实变异且原源码保持不变。

    Args:
        node_project: 具备本地工具的工程。
    """
    original = "export function increment(value) { return value + 1; }\n"
    (node_project / "a.mjs").write_text(original)
    (node_project / "test.mjs").write_text(
        'import assert from "node:assert/strict"; import {increment} from "./a.mjs"; assert.equal(increment(2),3);'
    )
    result = quality.mutation(
        node_project,
        {"a.mjs": "javascript"},
        {
            "inputs": ["a.mjs", "test.mjs", "package.json"],
            "argv": ["node", "test.mjs"],
            "jobs": 1,
            "timeout": 60,
        },
        node_project / "out",
    )
    assert result["status"] == "pass", result
    assert result["metrics"]["counts"]["Killed"] > 0
    assert (node_project / "a.mjs").read_text() == original


def test_vue_external_script_is_not_empty_success(node_project):
    """引用外部脚本的 Vue 文件不得被当作零复杂度通过。

    Args:
        node_project: 具备 Vue 解析器的工程。
    """
    (node_project / "Panel.vue").write_text(
        '<script src="./logic.js"></script><template><div /></template>'
    )
    result = quality.complexity(
        node_project, {"Panel.vue": "javascript"}, {}, node_project / "out"
    )
    assert result["status"] == "error"
    assert result["unparsed"]


def test_vue_script_complexity(node_project):
    """Vue script setup 的合法自闭合模板不能误报，但分支必须被检查。

    Args:
        node_project: 具备 Vue 解析器的工程。
    """
    (node_project / "Panel.vue").write_text(
        "<script setup>function choose(a,b) { if(a) return 1; if(b) return 2; return 0; }</script><template><div /></template>"
    )
    result = quality.complexity(
        node_project,
        {"Panel.vue": "javascript"},
        {"complexity": 1},
        node_project / "out",
    )
    assert result["status"] == "fail"
    assert any(item["rule"] == "complexity" for item in result["findings"])


def fake_binary(*args):
    """提供固定假工具入口供报告契约测试使用。

    Args:
        args: 被替代工具定位器的参数。
    """
    return ["fake-tool"]


@pytest.mark.parametrize(
    "log,blocked",
    [
        ("Error: listen EPERM: denied", True),
        ("listen EACCES", True),
        ("open EPERM", False),
    ],
)
def test_mutation_execution_failure(project, monkeypatch, log, blocked):
    """仅在监听被拒时给出对应提示，保留执行错误。

    Args:
        project: 临时工程。
        monkeypatch: 替换工具调用。
        log: 工具输出。
        blocked: 是否应提示监听权限。
    """

    def run(argv, root, path, timeout):
        """记录模拟错误。

        Args:
            argv: 工具参数。
            root: 工程路径。
            path: 日志文件。
            timeout: 运行时限。
        """
        path.write_text(log)
        return {"status": "error", "reason": "原始错误", "returncode": 1}

    monkeypatch.setattr(quality, "execute", run)
    result = quality.mutation(
        project,
        {"a.js": "javascript"},
        {"inputs": ["a.js"], "argv": ["node", "test.js"]},
        project,
    )
    assert result["status"] == "error"
    assert ("监听权限" in result["reason"]) == blocked
    if not blocked:
        assert result["reason"] == "原始错误"
