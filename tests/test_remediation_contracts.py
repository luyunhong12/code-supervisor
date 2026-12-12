"""报告比较、验证门禁、文档与类型检查的集成契约。"""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from code_supervisor import (
    cli,
    frontend,
    frontend_quality as quality,
    parameter_docs,
    reporting,
)
from code_supervisor.tasks import CheckError


@pytest.fixture
def project(tmp_path, monkeypatch):
    """创建独立工程并隔离外部工具定位。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
    """
    (tmp_path / "a.js").write_text("export const a = 1;\n" * 5)
    (tmp_path / "b.js").write_text("export const b = 2;\n" * 5)
    (tmp_path / "package-lock.json").write_text("{}")
    (tmp_path / "out").mkdir()
    monkeypatch.setattr(quality, "binary", fake_binary)
    return tmp_path


def fake_binary(*args):
    """返回不会被真实执行的工具入口。

    Args:
        args: 用于本项边界验证的输入参数。
    """
    return ["fixture-tool"]


def deliver(monkeypatch, module, data, filename, status="pass", text=None):
    """在工具边界注入原始报告，保留真实解析和门禁代码。

    Args:
        monkeypatch: 替换外部接口的测试夹具。
        module: 被测试的适配器模块。
        data: 输入的报告或配置数据。
        filename: 外部工具报告名称。
        status: 外部工具返回状态。
        text: 用于本项边界验证的输入参数。
    """

    def execute(argv, root, log, timeout, **kwargs):
        """提供外部工具协议响应。

        Args:
            argv: 外部工具命令参数。
            root: 被检查的项目根目录。
            log: 本轮工具日志路径。
            timeout: 工具超时秒数。
            kwargs: 额外的工具执行参数。
        """
        target = log.parent / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data) if text is None else text)
        return dict(status=status)

    monkeypatch.setattr(module, "execute", execute)


def report_time(path):
    """读取报告生成时间，用于选择最新一次 CLI 结果。

    Args:
        path: 需要读取的报告路径。
    """
    return path.stat().st_mtime_ns


@pytest.mark.parametrize("side", ["before", "after"])
def test_one_old_report_cannot_confirm_fix(side):
    """仅一侧缺策略证据也不能宣称修复已确认。

    Args:
        side: 用于本项边界验证的输入参数。
    """
    before = dict(
        root="/p",
        files={"a": "javascript"},
        config_sha256="x",
        policy_hashes={},
        source_unchanged=True,
        results=[
            dict(
                id="eslint",
                status="fail",
                findings=[dict(file="a", line=1, rule="x", message="x")],
            )
        ],
    )
    after = deepcopy(before)
    after["results"][0].update(status="pass", findings=[])
    (before if side == "before" else after).pop("policy_hashes")
    result = reporting.compare_reports(before, after)
    assert result["policy_unknown"] and result["unverified"] and not result["resolved"]


def test_check_option_change_invalidates_resolution():
    """外部适配器的实际选项变化也会改变比较范围。"""
    before = dict(
        root="/p",
        files={"a": "javascript"},
        config_sha256="x",
        policy_hashes={},
        source_unchanged=True,
        results=[
            dict(
                id="eslint",
                status="fail",
                configured_options={"a": 1},
                findings=[dict(file="a", line=1, rule="x", message="x")],
            )
        ],
    )
    after = deepcopy(before)
    after["results"][0].update(status="pass", configured_options={"a": 2}, findings=[])
    assert reporting.compare_reports(before, after)["unverified"]


def test_scope_and_snapshot_gate_without_old_findings(tmp_path, monkeypatch):
    """无旧诊断时也不能忽略独立的规则变化或无效快照。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
    """
    base = dict(
        root="/p",
        files={"a": "javascript"},
        config_sha256="x",
        policy_hashes={},
        source_unchanged=True,
        exit_code=0,
        results=[dict(id="eslint", status="pass", findings=[])],
    )
    for key, value in [("config_sha256", "changed"), ("source_unchanged", False)]:
        before = deepcopy(base)
        after = deepcopy(base)
        after[key] = value
        paths = [tmp_path / "before.json", tmp_path / "after.json"]
        for path, data in zip(paths, [before, after]):
            path.write_text(json.dumps(data))
        monkeypatch.setattr(
            "sys.argv", ["supervisor", "compare", *map(str, paths), "--fail-on-new"]
        )
        assert cli.main() == 2


def test_unverified_only_gate(tmp_path, monkeypatch):
    """较轻模式未执行旧问题对应检查时，不能把无新增误当可验证。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换外部接口的测试夹具。
    """
    before = dict(
        root="/p",
        files={"a": "javascript"},
        config_sha256="x",
        policy_hashes={},
        source_unchanged=True,
        exit_code=1,
        results=[
            dict(
                id="eslint",
                status="fail",
                findings=[dict(file="a", line=1, rule="x", message="x")],
            )
        ],
    )
    after = deepcopy(before)
    after["exit_code"] = 0
    after["results"][0].update(status="not-run", selected=False, findings=[])
    paths = [tmp_path / "before.json", tmp_path / "after.json"]
    for path, data in zip(paths, [before, after]):
        path.write_text(json.dumps(data))
    monkeypatch.setattr(
        "sys.argv", ["supervisor", "compare", *map(str, paths), "--fail-on-new"]
    )
    assert cli.main() == 2


@pytest.mark.parametrize("unparsed", [None, [dict(file="a.js", reason="语法错误")]])
def test_frontend_parameter_error_evidence(project, monkeypatch, unparsed):
    """参数审查只启用逐参数规则，并保留解析器的原始错误位置。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        unparsed: 用于本项边界验证的输入参数。
    """

    def check(root, files, options, output):
        """检查传递给前端规则的参数模式。

        Args:
            root: 被检查的项目根目录。
            files: 本次声明的源码范围。
            options: 调用方提供的检查设置。
            output: 独立报告目录。
        """
        assert options["parameters_only"] is True
        return dict(status="error", unparsed=unparsed, reason="执行失败")

    monkeypatch.setattr(frontend, "frontend_docs", check)
    result = parameter_docs.parameter_docs(
        project, {"a.js": "javascript"}, {"paths": []}, project / "out"
    )
    assert result["status"] == "error"
    assert result["unparsed"] == (unparsed or [dict(file="", reason="执行失败")])


def test_docs_default_checks_file_header(project, monkeypatch):
    """独立文档检查默认包含文件和组件契约，不降格为仅参数检查。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
    """

    def run(argv, root, log, timeout):
        """模拟读取正式的文档模式协议。

        Args:
            argv: 外部工具命令参数。
            root: 被检查的项目根目录。
            log: 本轮工具日志路径。
            timeout: 工具超时秒数。
        """
        manifest = json.loads(Path(argv[-2]).read_text())
        assert manifest["parametersOnly"] is False
        Path(argv[-1]).write_text('[{"file":"a.js","messages":[]}]')
        return dict(status="pass")

    monkeypatch.setattr(frontend, "execute", run)
    assert (
        frontend.frontend_docs(project, {"a.js": "javascript"}, {}, project / "out")[
            "status"
        ]
        == "pass"
    )


@pytest.mark.parametrize(
    "mode", ["config-error", "disabled", "missing", "silent-fail", "pass"]
)
def test_types_report_contract(project, monkeypatch, mode):
    """类型检查保留配置诊断、禁用指令和漏扫证据。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        mode: 用于本项边界验证的输入参数。
    """
    text = str(project / "a.js") + "\n"
    if mode == "config-error":
        text += "error TS5055: 配置错误\n"
    if mode == "disabled":
        (project / "a.js").write_text("// @ts-nocheck\nexport const a = 1;\n")
    if mode == "missing":
        text = ""
    deliver(
        monkeypatch,
        quality,
        None,
        "types.log",
        status="fail" if mode in {"silent-fail", "config-error"} else "pass",
        text=text,
    )
    if mode in {"missing", "silent-fail"}:
        with pytest.raises(CheckError):
            quality.types(project, {"a.js": "javascript"}, {}, project / "out")
    else:
        result = quality.types(project, {"a.js": "javascript"}, {}, project / "out")
        assert result["status"] == ("pass" if mode == "pass" else "fail")
        if mode != "pass":
            assert result["findings"][0]["line"] == 1


@pytest.mark.parametrize("mode", ["missing", "violation", "silent-fail"])
def test_dependency_evidence(project, monkeypatch, mode):
    """依赖失败必须有可定位的证据，缺少任何文件都不能放行。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
        mode: 用于本项边界验证的输入参数。
    """
    data = dict(
        modules=[] if mode == "missing" else [dict(source="a.js", dependencies=[])],
        summary=dict(
            violations=(
                []
                if mode != "violation"
                else [
                    dict(rule={"name": "no-circular"}, **{"from": "a.js", "to": "a.js"})
                ]
            )
        ),
    )
    deliver(
        monkeypatch,
        quality,
        data,
        "dependencies.json",
        status="fail" if mode == "silent-fail" else "pass",
    )
    if mode in {"missing", "silent-fail"}:
        with pytest.raises(CheckError):
            quality.dependencies(project, {"a.js": "javascript"}, {}, project / "out")
    else:
        result = quality.dependencies(
            project, {"a.js": "javascript"}, {}, project / "out"
        )
        assert result["status"] == "fail" and result["findings"][0]["line"] == 1


def test_mutation_vitest_configuration(project, monkeypatch):
    """Vitest 变异在输入副本加载配置，且每轮执行独立证据。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换外部接口的测试夹具。
    """
    (project / "vitest.config.mjs").write_text("export default {};")
    symlink = Path.symlink_to

    def directory_link(path, target, target_is_directory=False):
        """验证跨平台目录链接语义，同时创建真实链接。

        Args:
            path: 链接位置。
            target: 依赖目录。
            target_is_directory: Windows 创建目录链接所需的标志。
        """
        assert target_is_directory is True
        return symlink(path, target, target_is_directory=target_is_directory)

    monkeypatch.setattr(Path, "symlink_to", directory_link)

    def run(argv, root, log, timeout):
        """读取 Stryker 协议并返回有效的单个变异。

        Args:
            argv: 外部工具命令参数。
            root: 被检查的项目根目录。
            log: 本轮工具日志路径。
            timeout: 工具超时秒数。
        """
        cfg = json.loads(Path(argv[-1]).read_text())
        assert cfg["vitest"]["configFile"] == str(root / "vitest.config.mjs")
        assert cfg["plugins"] == [
            str(
                project
                / "node_modules/@stryker-mutator/vitest-runner/dist/src/index.js"
            )
        ]
        assert cfg["incremental"] is False and cfg["cleanTempDir"] is True
        assert (root / "node_modules").is_dir() or (root / "node_modules").is_symlink()
        Path(cfg["jsonReporter"]["fileName"]).write_text(
            json.dumps(
                {
                    "files": {
                        "a.js": dict(
                            source=(project / "a.js").read_text(),
                            mutants=[dict(status="Killed")],
                        )
                    }
                }
            )
        )
        return dict(status="pass")

    monkeypatch.setattr(quality, "execute", run)
    result = quality.mutation(
        project,
        {"a.js": "javascript"},
        dict(
            inputs=["a.js", "vitest.config.mjs"],
            runner="vitest",
            config="vitest.config.mjs",
        ),
        project / "out",
    )
    assert result["status"] == "pass"


@pytest.mark.parametrize("code", [1, 2])
def test_types_diagnostic_exit_codes(project, monkeypatch, code):
    """编译器的诊断退出码必须保留可定位问题，而非转为执行错误。

    Args:
        project: 本轮测试的独立工程。
        monkeypatch: 替换编译器入口。
        code: 编译器报告诊断时的退出码。
    """
    import sys

    def compiler(root, package, entry):
        """产生真实子进程退出码与编译器文本协议。

        Args:
            root: 工程根目录。
            package: 工具包名称。
            entry: 工具入口。
        """
        message = (
            str(root / "a.js")
            + "(3,7): error TS2322: invalid type\n"
            + str(root / "a.js")
        )
        return [
            sys.executable,
            "-c",
            "import sys; print(" + repr(message) + "); sys.exit(" + str(code) + ")",
        ]

    monkeypatch.setattr(quality, "binary", compiler)
    result = quality.types(project, {"a.js": "javascript"}, {}, project / "out")
    assert result["status"] == "fail"
    assert result["findings"][0]["file"] == "a.js"
    assert result["findings"][0]["line"] == 3
