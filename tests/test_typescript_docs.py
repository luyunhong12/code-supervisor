"""验证 TypeScript、TOML、INI 的真实语法与逐成员文档边界。"""

import os
from pathlib import Path

import pytest

from code_supervisor.frontend import frontend_docs


@pytest.fixture
def project(tmp_path):
    """提供锁定的前端解析器。

    Args:
        tmp_path: 独立工程目录。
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
    if not modules.is_dir():
        if os.environ.get("SUPERVISOR_REQUIRE_FRONTEND") == "1":
            pytest.fail("前端依赖缺失")
        pytest.skip("需安装前端依赖")
    (tmp_path / "node_modules").symlink_to(modules, target_is_directory=True)
    (tmp_path / "package.json").write_text('{"type":"module"}')
    (tmp_path / "out").mkdir()
    return tmp_path


def check_ts(project, source, suffix=".ts", parameters_only=False):
    """通过正式前端适配器检查真实 TypeScript 文本。

    Args:
        project: 独立工程目录。
        source: 输入源码。
        suffix: 语法后缀。
        parameters_only: 是否仅验证参数。
    """
    name = "entry" + suffix
    (project / name).write_text(source)
    return frontend_docs(
        project,
        {name: "javascript"},
        dict(parameters_only=parameters_only),
        project / "out",
    )


@pytest.mark.parametrize("suffix", [".ts", ".mts", ".cts", ".d.ts"])
def test_typescript_native_types_need_meaning_not_duplicate_types(project, suffix):
    """原生类型替代重复的 JSDoc 类型，但保留参数和返回语义。

    Args:
        project: 独立工程目录。
        suffix: TypeScript 文件后缀。
    """
    source = (
        "/** @file 类型工具。 */\n/** 保留输入。\n * @typeParam T - 输入的类型。\n * @param value - 原始值。\n * @returns 未修改的值。\n */\nexport function identity<T>(value: T): T"
        + (";" if suffix == ".d.ts" else " { return value; }")
    )
    assert check_ts(project, source, suffix)["status"] == "pass"


@pytest.mark.parametrize(
    "source,suffix",
    [
        (
            "/** @file 组件。 */\n/** 组件属性。 */\ninterface Props { /** 标题。 */ title: string }\n/** 展示标题。\n * @param props - 展示属性。\n * @returns 页面元素。\n */\nexport const Title = (props: Props) => <h1>{props.title}</h1>;",
            ".tsx",
        ),
        (
            '<!-- 类型组件。 -->\n<script setup lang="ts">\n/** 属性定义。 */\ninterface Props { /** 标题。 */ title: string }\ndefineProps<Props>();\n</script>\n<template><h1>标题</h1></template>',
            ".vue",
        ),
        (
            "/** @file 类型定义。 */\n/** 状态集合。 */\nexport enum State { /** 已开启。 */ On = 1 }\n/** 计数状态。 */\nexport class Counter { /** 当前值。 */ value: number = 0;\n/** 更新数值。\n * @param value - 新数值。\n */ set(value: number): void { this.value = value; } }",
            ".ts",
        ),
        (
            "/** @file 解构输入。 */\n/** 提取名称。\n * @param options - 配置对象。\n * @param options.name - 显示名称。\n * @returns 名称文本。\n */\nexport function name({name}: {name:string}): string { return name; }",
            ".ts",
        ),
    ],
)
def test_typescript_structures(project, source, suffix):
    """接口成员、TSX、Vue 类型宏、枚举及方法独立核对说明。

    Args:
        project: 独立工程目录。
        source: 有效结构。
        suffix: 对应文件后缀。
    """
    result = check_ts(project, source, suffix)
    assert result["status"] == "pass", result


@pytest.mark.parametrize(
    "source,rule",
    [
        ("export const value: number = 1;", "TS-DOC-FILE"),
        ("/** @file 类型。 */\ninterface User { name: string }", "TS-DOC-SUMMARY"),
        (
            "/** @file 类型。 */\n/** 转换。 @returns 结果。 */\nfunction convert(value: number): number {return value;}",
            "TS-DOC-PARAM",
        ),
        (
            "/** @file 类型。 */\n/** 转换。\n * @param wrong - 输入。\n * @returns 结果。\n */\nfunction convert(value: number): number {return value;}",
            "TS-DOC-PARAM",
        ),
        (
            "/** @file 类型。 */\n/** 转换。\n * @param value - value\n * @returns 结果。\n */\nfunction convert(value: number): number {return value;}",
            "TS-DOC-PARAM",
        ),
        (
            '/** @file 类型。 */\n/** 读取。 */\nfunction read(): string {return "x";}',
            "TS-DOC-RESULT",
        ),
        (
            '/** @file 类型。 */\n/** 拒绝。 */\nfunction reject(): never {throw Error("bad");}',
            "TS-DOC-RESULT",
        ),
        (
            "/** @file 类型。 */\n/** 类型容器。 */\ntype Box<T> = T;",
            "TS-DOC-TYPEPARAM",
        ),
    ],
)
def test_typescript_missing_contracts(project, source, rule):
    """说明缺失、错名及英文占位不能被类型声明掩盖。

    Args:
        project: 独立工程目录。
        source: 不完整契约。
        rule: 预期诊断。
    """
    result = check_ts(project, source)
    assert result["status"] == "fail"
    assert any(row["rule"] == rule for row in result["findings"])


def test_typescript_syntax_and_parameter_mode(project):
    """解析失败保留错误，参数模式不强求文件或返回说明。

    Args:
        project: 独立工程目录。
    """
    assert (
        check_ts(project, "function broken(value: ) {", parameters_only=True)["status"]
        == "error"
    )
    assert (
        check_ts(
            project,
            "/** @param value - 输入值。 */\nfunction pass(value: string) {return value;}",
            parameters_only=True,
        )["status"]
        == "pass"
    )


@pytest.mark.parametrize(
    "source",
    [
        'const value="/** @file 伪造说明。 */";',
        "// /** @file 伪造说明。 */\nconst value=1;",
    ],
)
def test_typescript_header_cannot_come_from_string_or_line_comment(project, source):
    """仅真正的文件 JSDoc 块可以提供文件说明。

    Args:
        project: 独立工程目录。
        source: 包含伪造说明的源码。
    """
    result = check_ts(project, source)
    assert any(r["rule"] == "TS-DOC-FILE" for r in result["findings"])


@pytest.mark.parametrize(
    "body",
    [
        "defineProps({title:String});",
        'defineEmits(["change"]);',
        "defineProps(external);",
        "export default {props: {title: String}};",
    ],
)
def test_vue_typescript_runtime_contracts_not_skipped(project, body):
    """TS 脚本中的运行时 Vue 接口也必须验证逐成员说明。

    Args:
        project: 独立工程目录。
        body: 缺说明的组件接口。
    """
    result = check_ts(
        project, '<!-- 组件。 --><script lang="ts">' + body + "</script>", ".vue"
    )
    assert result["status"] == "fail" and any(
        r["rule"] == "TS-DOC-VUE" for r in result["findings"]
    )


def test_typescript_memo_component_contract(project):
    """带类型参数的 React 包装组件仍关联变量声明的契约。

    Args:
        project: 独立工程目录。
    """
    source = "/** @file 组件。 */\n/** 属性。 */\ninterface Props { /** 标题。 */ title:string }\n/** 组件。\n * @param props - 属性。\n * @returns 视图。\n */\nconst Title = React.memo<Props>((props: Props) => <h1>{props.title}</h1>);"
    assert check_ts(project, source, ".tsx")["status"] == "pass"


def test_generated_vue_template_accepts_native_typescript(project):
    """初始化的 Vue 配置必须实际解析原生 TypeScript 脚本。

    Args:
        project: 带真实 Vue 工具链的独立工程。
    """
    from code_supervisor.frontend import eslint
    from code_supervisor.onboarding import scaffold_frontend

    scaffold_frontend(project, "vue")
    (project / "TypedPanel.vue").write_text(
        '<script setup lang="ts">\nconst count: number = 1;\n</script>\n'
        "<template>\n  <p>{{ count }}</p>\n</template>\n"
    )
    result = eslint(project, {"TypedPanel.vue": "javascript"}, {}, project / "out")
    assert result["status"] == "pass", result


@pytest.mark.parametrize(
    "declaration",
    [
        "/** 输入属性。 */\ntype Props = ImportedProps;",
        "/** 输入属性。 */\ninterface Props extends ImportedProps {}",
        "/** 输入属性。 */\ntype Props = Props;",
    ],
)
def test_vue_indirect_external_and_cyclic_types_fail_closed(project, declaration):
    """类型别名和继承不能掩盖无法枚举的 Vue 属性契约。

    Args:
        project: 独立前端工程。
        declaration: 无法完整展开的类型声明。
    """
    source = (
        '<!-- 类型组件。 -->\n<script setup lang="ts">\n'
        + declaration
        + "\ndefineProps<Props>();\n</script>\n<template><p /></template>\n"
    )
    result = check_ts(project, source, ".vue")
    assert result["status"] == "fail"
    assert any(row["rule"] == "TS-DOC-VUE" for row in result["findings"])


def test_vue_local_type_alias_and_inheritance_expand(project):
    """本地完整成员声明可经别名和接口继承复用。

    Args:
        project: 独立前端工程。
    """
    source = '<!-- 类型组件。 -->\n<script setup lang="ts">\n/** 基础输入。 */\ninterface Base { /** 显示名称。 */ name: string }\n/** 完整输入。 */\ninterface Local extends Base {}\n/** 属性别名。 */\ntype Props = Local;\ndefineProps<Props>();\n</script>\n<template><p /></template>\n'
    result = check_ts(project, source, ".vue")
    assert result["status"] == "pass", result
