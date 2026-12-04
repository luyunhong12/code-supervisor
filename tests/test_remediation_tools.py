"""真实工具验证类型检查、忽略规则和升级后的前端协议。"""

import json
import os
from pathlib import Path
import subprocess

import pytest

from code_supervisor import onboarding, frontend_quality as quality

MODULES = Path(
    os.environ.get(
        "FRONTEND_NODE_MODULES",
        str(
            Path(__file__).resolve().parents[1] / "examples/frontend-demo/node_modules"
        ),
    )
)


@pytest.mark.parametrize("case", ["clean", "assignment", "implicit-any"])
def test_generated_type_configuration(tmp_path, case):
    """生成配置实际检查 JS 与严格类型，并保持业务文件只读。

    Args:
        tmp_path: 独立工程目录。
        case: 要验证的边界情形。
    """
    (tmp_path / "node_modules/@types/node").mkdir(parents=True)
    (tmp_path / "node_modules/@types/node/index.d.ts").write_text(
        "declare const vendor: MissingVendorType;\n"
    )
    source = {
        "clean": "export const value = 1;\n",
        "assignment": '/** @type {number} */\nexport const value="bad";\n',
        "implicit-any": "export function identity(value) { return value; }\n",
    }[case]
    (tmp_path / "a.js").write_text(source)
    onboarding.scaffold_frontend(tmp_path, "javascript")
    # 此处只检查业务文件，ESLint 配置由其独立工具验证。
    config = json.loads((tmp_path / "tsconfig.json").read_text())
    config["include"] = ["a.js"]
    (tmp_path / "tsconfig.json").write_text(json.dumps(config))
    done = subprocess.run(
        [
            "node",
            str(MODULES / "typescript/bin/tsc"),
            "--project",
            str(tmp_path / "tsconfig.json"),
            "--pretty",
            "false",
        ],
        capture_output=True,
        text=True,
    )
    if case == "clean":
        assert done.returncode == 0, done.stdout
    else:
        assert ("TS2322" if case == "assignment" else "TS7006") in done.stdout
    assert (tmp_path / "a.js").read_text() == source
    assert not list(tmp_path.glob("*.js.map"))


@pytest.mark.parametrize("extends", [False, True, "default-roots"])
def test_type_adapter_checks_and_never_emits(tmp_path, monkeypatch, extends):
    """即便父配置试图关闭检查或开启输出，适配器仍强制执行安全的 checkJs。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
        extends: 是否配置试图关闭检查的父配置。
    """
    (tmp_path / "node_modules/@types/node").mkdir(parents=True)
    (tmp_path / "node_modules/@types/node/index.d.ts").write_text(
        "declare const vendor: MissingVendorType;\n"
    )
    output = tmp_path.parent / (tmp_path.name + "-evidence")
    output.mkdir()
    source = '/** @type {number} */\nexport const value="bad";\n'
    (tmp_path / "a.js").write_text(source)

    def binary(root, package, entry):
        """从测试工具链定位编译器，保留项目内的独立类型声明。

        Args:
            root: 被检查的项目根目录。
            package: 用于本项边界验证的输入参数。
            entry: 用于本项边界验证的输入参数。
        """
        return ["node", str(MODULES / package / entry)]

    monkeypatch.setattr(quality, "binary", binary)
    original_link = Path.symlink_to
    links = []

    def directory_link(path, target, target_is_directory=False):
        """保存真实链接行为，确认 Windows 所需的目录链接标识。

        Args:
            path: 报告目录的依赖链接。
            target: 工程依赖目录。
            target_is_directory: 是否明确建立目录链接。
        """
        links.append(target_is_directory)
        return original_link(path, target, target_is_directory=target_is_directory)

    monkeypatch.setattr(Path, "symlink_to", directory_link)
    options = {}
    if extends:
        config = dict(
            compilerOptions=dict(
                allowJs=False,
                checkJs=False,
                noCheck=True,
                noEmit=False,
                skipLibCheck=True,
                types=["node"],
                typeRoots=[str(tmp_path / "node_modules/@types")],
            )
        )
        if extends == "default-roots":
            del config["compilerOptions"]["typeRoots"]
        (tmp_path / "parent.json").write_text(json.dumps(config))
        options["config"] = "parent.json"
    result = quality.types(tmp_path, {"a.js": "javascript"}, options, output)
    assert result["status"] == "fail" and any(
        r["rule"] == "TS2322" for r in result["findings"]
    )
    assert (tmp_path / "a.js").read_text() == source
    (tmp_path / "a.js").write_text("export const value=1;\n")
    result = quality.types(tmp_path, {"a.js": "javascript"}, options, output)
    assert result["status"] == "pass", result
    assert (tmp_path / "a.js").read_text() == "export const value=1;\n"
    assert links == [True]


def test_gitignored_source_still_checked_for_duplicates(tmp_path):
    """显式扫描文件即使被 gitignore 排除，也必须进入重复率统计。

    Args:
        tmp_path: 独立工程目录。
    """
    (tmp_path / "node_modules").symlink_to(MODULES, target_is_directory=True)
    (tmp_path / "package.json").write_text('{"type":"module"}')
    (tmp_path / "out").mkdir()
    (tmp_path / ".gitignore").write_text("a.js\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    source = "export function total(values) {\n let sum=0;\n for (const x of values) {\n sum += x;\n }\n return sum;\n}\n"
    for name in ["a.js", "b.js"]:
        (tmp_path / name).write_text(source)
    result = quality.duplicates(
        tmp_path,
        {"a.js": "javascript", "b.js": "javascript"},
        dict(min_lines=2, min_tokens=10, maximum=0),
        tmp_path / "out",
    )
    assert result["status"] == "fail" and result["findings"]


def test_adapter_strict_implicit_any(tmp_path, monkeypatch):
    """默认类型检查必须拒绝隐式 any 参数。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换工具入口。
    """
    (tmp_path / "node_modules").symlink_to(MODULES, target_is_directory=True)
    (tmp_path / "out").mkdir()
    (tmp_path / "a.js").write_text(
        "export function identity(value) { return value; }\n"
    )
    result = quality.types(tmp_path, {"a.js": "javascript"}, {}, tmp_path / "out")
    assert result["status"] == "fail"
    issue = next(i for i in result["findings"] if i["rule"] == "TS7006")
    assert issue["file"] == "a.js" and issue["line"] == 1


def test_erased_type_dependency_obeys_layer_boundary(tmp_path):
    """编译擦除的类型依赖也必须接受模块边界检查。

    Args:
        tmp_path: 独立工程目录。
    """
    (tmp_path / "node_modules").symlink_to(MODULES, target_is_directory=True)
    (tmp_path / "out").mkdir()
    (tmp_path / "a.ts").write_text(
        "import type { Model } from './b';\nexport type Result = Model;\n"
    )
    (tmp_path / "b.ts").write_text("export interface Model { value: string }\n")
    result = quality.dependencies(
        tmp_path,
        {"a.ts": "javascript", "b.ts": "javascript"},
        {"forbidden": [{"from": "^a\\.ts$", "to": "^b\\.ts$"}]},
        tmp_path / "out",
    )
    assert result["status"] == "fail"
    assert any("layer-0" in i["message"] for i in result["findings"])
