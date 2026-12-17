"""验证真实 JS/Vue/React 注释规则及参数检查的执行边界。"""

import os
from pathlib import Path

import pytest

from code_supervisor.adapters import advanced_checks
from code_supervisor.frontend import frontend_docs
from code_supervisor.parameter_docs import parameter_docs

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def project(tmp_path):
    """使用示例锁定的真实 Node 依赖创建独立工程。

    Args:
        tmp_path: pytest 分配的临时目录。
    """
    modules = Path(
        os.environ.get(
            "FRONTEND_NODE_MODULES", str(ROOT / "examples/frontend-demo/node_modules")
        )
    )
    if not (modules / "eslint-plugin-jsdoc").exists():
        if os.environ.get("SUPERVISOR_REQUIRE_FRONTEND") == "1":
            pytest.fail("前端 CI 依赖缺失，禁止跳过真实工具检查")
        pytest.skip("先在 examples/frontend-demo 运行 npm ci --ignore-scripts")
    (tmp_path / "node_modules").symlink_to(modules, target_is_directory=True)
    (tmp_path / "package.json").write_text('{"type":"module"}')
    return tmp_path


def check(project, source, suffix=".mjs", parameters_only=False):
    """检查一份真实源码并返回诊断。

    Args:
        project: 临时工程根目录。
        source: 待验证的源码文本。
        suffix: 解析器选择后缀。
        parameters_only: 是否只检查参数契约。
    """
    name = "entry" + suffix
    (project / name).write_text(source)
    output = project / "report"
    output.mkdir(exist_ok=True)
    return frontend_docs(
        project, {name: "javascript"}, {"parameters_only": parameters_only}, output
    )


@pytest.mark.parametrize(
    "source,suffix",
    [
        (
            "/** @file 中文模块。 */\n/** 返回标识。\n * @param {string} name - 中文名称。\n * @returns {string} 标识文本。\n */\nexport function identity(name) {return name;}",
            ".mjs",
        ),
        (
            "/** @file 中文模块。 */\n/** 创建组件。\n * @param {object} props - 展示属性。\n * @param {string} props.title - 标题文案。\n * @returns {object} 渲染元素。\n */\nexport function Title({title}) {return <h1>{title}</h1>;}",
            ".jsx",
        ),
        (
            '<!-- 中文组件用途。 -->\n<script setup>\ndefineProps({\n/** 标题用途。 */\ntitle: String});\ndefineEmits([\n/** 确认时通知父组件。 */\n"confirm"]);\n</script>\n<template><div /></template>',
            ".vue",
        ),
        ("/** @file 中文模块。 */\n[1,2].map(value => value + 1);", ".js"),
        (
            "/** @file 中文模块。 */\n/** 设置标志。\n * @param {boolean} enabled - 是否启用。\n */\nfunction setEnabled(enabled) { globalThis.enabled = enabled; }",
            ".cjs",
        ),
        (
            "/** @file 中文模块。 */\n/** 列举标识。\n * @yields {number} 当前标识。\n */\nfunction* ids() {yield 1;}",
            ".mjs",
        ),
    ],
)
def test_valid_contracts(project, source, suffix):
    """有效的 JS、React、Vue、无返回值函数和简单回调允许通过。

    Args:
        project: 测试工程。
        source: 合规源码。
        suffix: 源码后缀。
    """
    result = check(project, source, suffix)
    assert result["status"] == "pass", result


@pytest.mark.parametrize(
    "source,suffix,rule",
    [
        ("export function run(value) {return value;}", ".mjs", "jsdoc/require-jsdoc"),
        (
            "/** @file 中文文件。 */\n/** 转换。\n * @param {string} wrong - 参数。\n * @returns {string} 结果。\n */\nfunction run(value) {return value;}",
            ".mjs",
            "jsdoc/check-param-names",
        ),
        (
            "/** @file 中文文件。 */\n/** 获取值。\n * @param {object} options - 参数。\n * @returns {string} 名称。\n */\nfunction run({name}) {return name;}",
            ".mjs",
            "jsdoc/require-param",
        ),
        (
            "/** @file 中文文件。 */\n/** Return value.\n * @param {string} name - English only.\n * @returns {string} English only.\n */\nfunction run(name) {return name;}",
            ".mjs",
            "supervisor/chinese-contract",
        ),
        (
            "/** @file 中文文件。 */\n/** 计算结果。 */\nfunction run() {return 1;}",
            ".mjs",
            "jsdoc/require-returns",
        ),
        (
            '/** @file 中文文件。 */\n/** 拒绝无效请求。 */\nfunction run() {throw new Error("no");}',
            ".mjs",
            "jsdoc/require-throws",
        ),
        (
            "/** @file 中文文件。 */\n/** 产生数据。 */\nfunction* run() {yield 1;}",
            ".mjs",
            "jsdoc/require-yields",
        ),
        (
            "<!-- 中文组件。 --><script setup>defineProps({title: String});</script>",
            ".vue",
            "supervisor/chinese-contract",
        ),
        (
            '<!-- 中文组件。 --><script setup>defineEmits(["save"]);</script>',
            ".vue",
            "supervisor/chinese-contract",
        ),
        (
            '<!-- 中文组件。 --><script>export default { props: {title: String}, emits: ["save"] };</script>',
            ".vue",
            "supervisor/chinese-contract",
        ),
        (
            "<!-- 中文组件。 --><script setup>defineProps(other);</script>",
            ".vue",
            "supervisor/chinese-contract",
        ),
        (
            '<!-- 中文组件。 --><script src="./external.js"></script>',
            ".vue",
            "supervisor/chinese-contract",
        ),
        (
            '<!-- 中文组件。 --><script lang="ts">function missing(value: string) {return value;}</script>',
            ".vue",
            "TS-DOC-PARAM",
        ),
        (
            "/** @file 中文文件。 */\nconst title = memo(() => <h1>Hello</h1>);",
            ".jsx",
            "jsdoc/require-jsdoc",
        ),
        (
            "/* eslint-disable */\nfunction missing(name) {return name;}",
            ".mjs",
            "jsdoc/require-jsdoc",
        ),
    ],
)
def test_invalid_contracts(project, source, suffix, rule):
    """反例必须得到指定的真实规则诊断，不允许忽略或伪通过。

    Args:
        project: 测试工程。
        source: 不符合契约的源码。
        suffix: 源码后缀。
        rule: 必须出现的诊断规则。
    """
    result = check(project, source, suffix)
    assert result["status"] == "fail", result
    assert rule in {item["rule"] for item in result["findings"]}, result


def test_parse_error(project):
    """语法无法解析时明确返回执行错误。

    Args:
        project: 测试工程。
    """
    assert check(project, "export function ( {")["status"] == "error"


def test_typescript_without_header_reports_missing_contract(project):
    """当前 JS 规则不得把未支持的 TS 文档当作通过。

    Args:
        project: 测试工程。
    """
    assert check(project, "const a: number = 1;", ".ts")["status"] == "fail"


def test_parameters_integration(project):
    """通用参数检查复用 JS 规则，并保留独立证据。

    Args:
        project: 测试工程。
    """
    (project / "entry.mjs").write_text("function missing(value) {return value;}")
    result = parameter_docs(
        project, {"entry.mjs": "javascript"}, {"paths": []}, project
    )
    assert result["status"] == "fail"
    assert result["frontend"]["findings"]
    assert not result["unparsed"]


def test_parameter_execution_gate(tmp_path):
    """包含前端时加载 Node 插件也需要执行开关。

    Args:
        tmp_path: 独立输出目录。
    """
    cfg = {"checks": ["parameter-docs"], "settings": {"parameter-docs": {"paths": []}}}
    result = advanced_checks(
        tmp_path, cfg, {"entry.js": "javascript"}, tmp_path, "quick", False
    )
    assert result[0]["status"] == "not-run"


def test_missing_dependencies(tmp_path):
    """缺少项目本地依赖必须报错，不能自动下载或当成通过。

    Args:
        tmp_path: 不包含 Node 依赖的工程目录。
    """
    assert check(tmp_path, "/** @file 中文文件。 */")["status"] == "error"


def test_reject_out_of_scope(project):
    """文件子集不得越过已发现范围。

    Args:
        project: 测试工程。
    """
    result = frontend_docs(
        project, {"entry.js": "javascript"}, {"files": ["../outside.js"]}, project
    )
    assert result["status"] == "error"


def test_parameter_mode_checks_chinese(project):
    """逐参数模式也必须核对中文含义，不能只有类型和英文说明。

    Args:
        project: 测试工程。
    """
    source = "/** Identity.\n * @param {string} name - English only.\n */\nfunction identity(name) {return name;}"
    result = check(project, source, parameters_only=True)
    assert result["status"] == "fail"
    assert any(
        item["rule"] == "supervisor/chinese-contract" for item in result["findings"]
    )


def test_parameter_mode_does_not_require_file_or_returns(project):
    """逐参数模式只检查契约参数，不重复文件头和返回值门禁。

    Args:
        project: 测试工程。
    """
    source = "/** Identity.\n * @param {string} name - 用户名称。\n */\nfunction identity(name) {return name;}"
    assert check(project, source, parameters_only=True)["status"] == "pass"


def test_precision_review(project, monkeypatch):
    """带小数的文本可以被舍入为整数，单参数转换后的判断需复核。

    Args:
        project: 具有已安装依赖的工具目录。
        monkeypatch: 指向随测试安装的工具依赖。
    """
    monkeypatch.setattr("code_supervisor.frontend.TOOL_ROOT", project)
    tmp_path = project / "app"
    tmp_path.mkdir()
    (tmp_path / "web").mkdir()
    (tmp_path / "web/package.json").write_text("{}")
    (tmp_path / "web/app.js").write_text(
        """function parse(s){const n=Number(s);return Number.isFinite(n)?n:NaN;}
const raw=parse(input);
Number.isInteger(raw);
Number.isSafeInteger(Number("9007199254740990.1"));
Number.isInteger(42);
"""
    )
    row = frontend_docs(tmp_path, {"web/app.js": "javascript"}, {}, tmp_path)
    assert row["status"] == "fail"
    assert [r["line"] for r in row["exceptions"]] == [3, 4]


def test_precision_delegation(project):
    """跨函数追踪别名、返回分支和实参，保留递归与局部重绑定边界。

    Args:
        project: 前端工程目录。
    """
    row = check(
        project,
        """const parse = s => Number(s);
function read(s) { const x = parse(s); return valid ? x : NaN; }
const identity = x => x;
const y = identity(read(text));
Number.isSafeInteger(y);
function shadow(Number){ return Number.isInteger(Number(text)); }
function recur(a){return recur(a);}
Number.isInteger(recur(text));
Number.isInteger(identity(42));
""",
    )
    assert row["status"] == "fail"
    assert [(r["line"], r["rule"]) for r in row["exceptions"]] == [
        (5, "JS-INTEGER-PRECISION")
    ]


def test_inline_warning_and_parse_failure(project):
    """禁用注释失效是配置警告，语法错误仍阻止完整分析。

    Args:
        project: 带真实 ESLint 依赖的项目。
    """
    (project / "a.js").write_text(
        "// eslint-disable-next-line no-alert\nalert('test');"
    )
    result = frontend_docs(project, {"a.js": "javascript"}, {}, project)
    assert result["status"] == "fail" and result["unparsed"] == []
    rules = {r["rule"] for r in result["findings"]}
    assert "ESLINT-CONFIG-WARNING" in rules and "JS-DOC-PARSE" not in rules
    (project / "a.js").write_text("function bad( {")
    result = frontend_docs(project, {"a.js": "javascript"}, {}, project)
    assert result["status"] == "error" and result["unparsed"]
    assert result["findings"][0]["rule"] == "JS-DOC-PARSE"
