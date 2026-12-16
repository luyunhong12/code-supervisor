"""C++ 构建和检测器的失败协议及隔离变异边界。"""

import json

import pytest

from code_supervisor import native
from code_supervisor.tasks import CheckError
from test_tool_contracts import install_runner, native_workspace


@pytest.mark.parametrize(
    "flags,marker,expected",
    [
        ("", False, "pass"),
        ("--coverage -O0", True, "pass"),
        ("--coverage -O0", False, "error"),
    ],
)
def test_prepare_verifies_real_compile_flags(
    tmp_path, monkeypatch, flags, marker, expected
):
    """插桩开关必须出现在自有文件的真实编译命令中。

    Args:
        tmp_path: 独立构建根目录。
        monkeypatch: 进程与副本边界替换器。
        flags: 请求的插桩选项。
        marker: 编译数据库是否保留插桩选项。
        expected: 预期状态。
    """

    def snapshot(*args):
        """返回准备好的独立目录。

        Args:
            args: 快照边界参数。
        """
        return tmp_path

    monkeypatch.setattr(native, "snapshot", snapshot)
    commands = [
        dict(
            file=str(tmp_path / "a.cc"),
            command="g++ " + ("--coverage" if marker else ""),
        )
    ]
    calls = install_runner(
        monkeypatch, native, tmp_path, {".build/compile_commands.json": commands}
    )
    if expected == "error":
        with pytest.raises(CheckError, match="插桩"):
            native.prepare(tmp_path, {}, tmp_path, flags)
    else:
        work, build = native.prepare(
            tmp_path, dict(jobs=3, configure_args=["-DEXTRA=ON"]), tmp_path, flags
        )
        assert work == tmp_path and build == tmp_path / ".build"
        assert calls[0][0][0][-1] == "-DEXTRA=ON"
        assert calls[1][0][0][-2:] == ["--parallel", "3"]
        if flags:
            assert "-DCMAKE_CXX_FLAGS=" + flags in calls[0][0][0]
    with pytest.raises(CheckError, match="越界"):
        native.prepare(tmp_path, dict(cmake_source=".."), tmp_path)


@pytest.mark.parametrize("code,expected", [(0, "pass"), (8, "fail")])
def test_cpp_build_reports_test_result(tmp_path, monkeypatch, code, expected):
    """构建完成后仍按实际测试退出码判定。

    Args:
        tmp_path: 测试输出目录。
        monkeypatch: 工具替换器。
        code: CTest 退出码。
        expected: 预期检查状态。
    """
    native_workspace(monkeypatch, tmp_path)
    install_runner(
        monkeypatch,
        native,
        tmp_path,
        {
            "ctest.xml": "<testsuite><testcase>"
            + ("<failure/>" if code else "")
            + "</testcase></testsuite>"
        },
        code,
    )
    result = native.cpp_build(tmp_path, {}, {}, tmp_path)
    assert result["status"] == expected and result["tests"] == 1


@pytest.mark.parametrize(
    "text,code,expected",
    [
        ("", 0, "pass"),
        ("a.cc:3:4: warning: bad usage\n", 1, "fail"),
        ("", 1, "error"),
        ("clang-diagnostic-error", 1, "error"),
    ],
)
def test_clang_tidy_protocol(tmp_path, monkeypatch, text, code, expected):
    """编译错误及无可解析诊断的失败不能变成普通候选。

    Args:
        tmp_path: 构建目录。
        monkeypatch: 工具替换器。
        text: 工具诊断文本。
        code: 工具退出码。
        expected: 预期状态。
    """
    build, _ = native_workspace(monkeypatch, tmp_path)
    (tmp_path / "a.cc").write_text("int main() { return 0; }\n")
    (build / "compile_commands.json").write_text(
        json.dumps(
            [dict(file=str(tmp_path / "a.cc")), dict(file="/outside/not-own.cc")]
        )
    )
    install_runner(monkeypatch, native, tmp_path, {"tool.log": text}, code)
    if expected == "error":
        with pytest.raises(CheckError):
            native.clang_tidy(tmp_path, {"a.cc": "cpp"}, {}, tmp_path)
    else:
        result = native.clang_tidy(tmp_path, {"a.cc": "cpp"}, {}, tmp_path)
        assert result["status"] == expected and result["translation_units"] == ["a.cc"]
        if expected == "fail":
            assert result["findings"] == [
                dict(file="a.cc", line=3, rule="CLANG-TIDY", message="bad usage")
            ]
    (build / "compile_commands.json").write_text("[]")
    with pytest.raises(CheckError, match="不含"):
        native.clang_tidy(tmp_path, {"a.cc": "cpp"}, {}, tmp_path)


def test_clang_failure_after_previous_warning(tmp_path, monkeypatch):
    """前一翻译单元的警告不能掩盖后一单元执行失败。

    Args:
        tmp_path: 模拟编译数据库目录。
        monkeypatch: 替换运行边界。
    """
    build, _ = native_workspace(monkeypatch, tmp_path)
    (tmp_path / "a.cc").write_text("int main() { return 0; }\n")
    (build / "compile_commands.json").write_text(
        json.dumps([dict(file=str(tmp_path / name)) for name in ["a.cc", "b.cc"]])
    )

    (tmp_path / "b.cc").write_text("int b() { return 0; }\n")

    def run(command, work, output, label, *args, **kwargs):
        """模拟首项正常诊断与第二项无诊断失败。

        Args:
            command: 工具参数。
            work: 副本目录。
            output: 证据目录。
            label: 日志前缀。
            args: 超时等附加位置参数。
            kwargs: 退出码配置。
        """
        log = output / (label + ".log")
        log.write_text("a.cc:1:1: warning: first\n" if label == "tidy-0" else "")
        return log, 1

    install_runner(monkeypatch, native, tmp_path, {})
    monkeypatch.setattr(native, "run", run)
    with pytest.raises(CheckError, match="无可解析诊断"):
        native.clang_tidy(tmp_path, {"a.cc": "cpp", "b.cc": "cpp"}, {}, tmp_path)


def test_clang_relative_database_path(tmp_path, monkeypatch):
    """编译数据库的相对 file 按该项 directory 解析。

    Args:
        tmp_path: 工程目录。
        monkeypatch: 工具替换器。
    """
    build, _ = native_workspace(monkeypatch, tmp_path)
    (tmp_path / "a.cc").write_text("int main() { return 0; }\n")
    (build / "compile_commands.json").write_text(
        json.dumps([dict(directory=str(tmp_path), file="a.cc")])
    )
    install_runner(monkeypatch, native, tmp_path, {"tool.log": ""})
    assert native.clang_tidy(tmp_path, {"a.cc": "cpp"}, {}, tmp_path)[
        "translation_units"
    ] == ["a.cc"]


@pytest.mark.parametrize("threshold,expected", [(1, "fail"), (2, "pass")])
def test_complexity_threshold(tmp_path, threshold, expected):
    """圈复杂度达到门槛时报告，空函数集合不能通过。

    Args:
        tmp_path: 源码目录。
        threshold: 复杂度门槛。
        expected: 预期状态。
    """
    (tmp_path / "a.cc").write_text("int f(){ return 1; }")
    result = native.cpp_complexity(
        tmp_path, {"a.cc": "cpp"}, dict(threshold=threshold), tmp_path
    )
    assert result["status"] == expected
    if expected == "fail":
        assert result["findings"][0]["line"] == 1
    (tmp_path / "a.cc").write_text("int value;")
    with pytest.raises(CheckError):
        native.cpp_complexity(tmp_path, {"a.cc": "cpp"}, {}, tmp_path)


@pytest.mark.parametrize(
    "compile_code,test_code,budget,error,expected",
    [
        (0, 8, 10, False, "pass"),
        (0, 0, 10, False, "fail"),
        (1, 0, 10, False, "error"),
        (2, 0, 10, False, "error"),
        (0, 8, 1, False, "error"),
        (1, 0, 1, False, "error"),
        (0, 8, 1, True, "error"),
        (0, 8, 10, True, "error"),
    ],
)
def test_cpp_mutation_classification_and_restore(
    tmp_path, monkeypatch, compile_code, test_code, budget, error, expected
):
    """编译无效、存活、预算耗尽和执行错误分别分类，源文件始终恢复。

    Args:
        tmp_path: 隔离源码目录。
        monkeypatch: 工具边界替换器。
        compile_code: 变异构建退出码。
        test_code: 变异测试退出码。
        budget: 允许执行的变异数。
        error: 是否模拟测试基础设施错误。
        expected: 预期检查状态。
    """
    original = b"int f(int x){ return x + 1 + 2; }"
    (tmp_path / "a.cc").write_bytes(original)
    native_workspace(monkeypatch, tmp_path)
    install_runner(monkeypatch, native, tmp_path, {}, compile_code)

    def test(work, build, options, output, label, accept_failure=False):
        """基线通过，变异阶段返回指定状态。

        Args:
            work: 副本目录。
            build: 构建目录。
            options: 检查配置。
            output: 证据目录。
            label: 当前执行阶段。
            accept_failure: 是否允许测试失败退出码。
        """
        if label == "baseline":
            return 0, output / "base.log", 1
        assert accept_failure is True
        if error:
            raise CheckError("运行库不可用")
        assert (work / "a.cc").read_bytes() != original
        return test_code, output / "test.log", 1

    monkeypatch.setattr(native, "test_project", test)
    result = native.cpp_mutation(
        tmp_path, {"a.cc": "cpp"}, dict(max_mutants=budget), tmp_path
    )
    assert result["status"] == expected
    assert (tmp_path / "a.cc").read_bytes() == original
    rows = json.loads((tmp_path / "cpp-mutation.json").read_text())
    expected_outcome = (
        "error"
        if error
        else "invalid" if compile_code else "survived" if test_code == 0 else "killed"
    )
    assert rows[0]["outcome"] == expected_outcome
    assert result["attempted"] == min(2, budget)
    if budget == 1:
        assert rows[1]["outcome"] == "budget-exhausted"
    if expected == "pass":
        assert result["executed"] == 2


def test_cpp_mutation_sites_ignore_globals_and_literals():
    """只变异函数体真实运算符，位置使用字节偏移和一基行号。"""
    source = b'int global=1+2;\nint f(int a){ const char *s="+"; return a+1; }'
    rows = native.mutation_sites(source)
    assert len(rows) == 1
    assert rows[0]["line"] == 2 and source[rows[0]["start"] : rows[0]["end"]] == b"+"
    assert rows[0]["replacement"] == "-"
    with pytest.raises(CheckError):
        native.mutation_sites(b"int f( ;")


@pytest.mark.parametrize("count,expected", [(2, "pass"), (1, "error")])
def test_multi_package_mutant(tmp_path, monkeypatch, count, expected):
    """各次多包变异独立构建，基线用例数变化不能计为杀死。

    Args:
        tmp_path: 隔离目录。
        monkeypatch: 替换构建和测试边界。
        count: 变异后用例数量。
        expected: 应得状态。
    """
    from code_supervisor.adapters import validate_settings

    source = tmp_path / "src/a.cc"
    source.parent.mkdir()
    source.write_text("int add(int x){return x+1;}")
    options = dict(inputs=["src"], colcon_packages=["alpha", "beta"])
    validate_settings({"cpp-mutation": options})

    def prepare(root, options, output):
        """按真实输入创建独立的变异副本。

        Args:
            root: 输入根目录。
            options: 多包设置。
            output: 本次构建目录。
        """
        work = native.snapshot(root, output, options)
        return work, work / "build"

    def test(work, build, options, output, label, accept_failure=False):
        """核对每轮测试使用的副本。

        Args:
            work: 副本路径。
            build: 构建目录。
            options: 检查设置。
            output: 证据目录。
            label: 当前阶段。
            accept_failure: 是否允许失败退出。
        """
        assert work / "build" == build and len(options["colcon_packages"]) == 2
        if label == "baseline":
            assert not accept_failure and work == output / "workspace"
            return 0, output / "baseline.json", 2
        assert accept_failure and work == output / "mutant-build-0/workspace"
        assert "x-1" in (work / "src/a.cc").read_text()
        return 8, output / "test.json", count

    monkeypatch.setattr(native, "prepare", prepare)
    monkeypatch.setattr(native, "test_project", test)
    out = tmp_path / "out"
    out.mkdir()
    result = native.cpp_mutation(tmp_path, {"src/a.cc": "cpp"}, options, out)
    assert result["status"] == expected
    assert "x+1" in source.read_text()
    assert source.read_bytes() == (out / "workspace/src/a.cc").read_bytes()


def test_ctest_timeout_is_not_a_kill(tmp_path, monkeypatch):
    """CTest 返回 8 且用例超时时不能计入有效变异。

    Args:
        tmp_path: 模拟的构建目录。
        monkeypatch: 替换工具调用。
    """
    xml = '<testsuite tests="1" failures="1"><testcase status="fail"><failure message="Timeout"/></testcase></testsuite>'
    install_runner(monkeypatch, native, tmp_path, {"mutant.xml": xml}, 8)
    with pytest.raises(CheckError, match="超时"):
        native.test_project(tmp_path, tmp_path, {}, tmp_path, "mutant", True)


def test_ctest_old_report(tmp_path, monkeypatch):
    """拒绝命令运行前已经存在的成功报告。

    Args:
        tmp_path: 临时构建目录。
        monkeypatch: 模拟工具。
    """
    (tmp_path / "run.xml").write_text("<testsuite><testcase/></testsuite>")
    calls = install_runner(monkeypatch, native, tmp_path, {})
    with pytest.raises(CheckError, match="复用"):
        native.test_project(tmp_path, tmp_path, {}, tmp_path, "run")
    assert not calls


def test_tidy_policy(tmp_path, monkeypatch):
    """附加规则不能关闭统一组，本机未启用的名称必须报错。

    Args:
        tmp_path: 临时证据路径。
        monkeypatch: 替换工具执行器。
    """
    from code_supervisor.adapters import validate_settings

    for values in [["-*"], ["bad,other"], [], ["a", "a"]]:
        with pytest.raises(ValueError, match="extra_checks"):
            validate_settings({"clang-tidy": dict(extra_checks=values)})
    options = dict(extra_checks=["concurrency-mt-unsafe"])
    validate_settings({"clang-tidy": options})
    install_runner(
        monkeypatch, native, tmp_path, {"tool.log": "  concurrency-mt-unsafe\n"}
    )
    assert (
        native.tidy_policy(options, tmp_path)
        == "--checks=-*,clang-analyzer-*,bugprone-*,performance-*,concurrency-mt-unsafe"
    )
    with pytest.raises(CheckError, match="没有启用"):
        native.tidy_policy(dict(extra_checks=["absent"]), tmp_path)


def test_extended_mutants():
    """仅在函数体内变异布尔常量，支持闭区间边界。"""
    source = b"bool g=true; bool f(int n,bool x=true){if(n>=2 && n<=3)return false; return true;}"
    assert sorted(r["original"] for r in native.mutation_sites(source, True)) == [
        "&&",
        "<=",
        ">=",
        "false",
        "true",
    ]
    assert [r["original"] for r in native.mutation_sites(source)] == ["&&"]


def test_equivalence_evidence(tmp_path, monkeypatch):
    """人工复核不免除存活诊断，源码变化后旧记录失效。

    Args:
        tmp_path: 变异副本。
        monkeypatch: 模拟编译运行边界。
    """
    from code_supervisor.adapters import validate_settings

    native_workspace(monkeypatch, tmp_path)
    install_runner(monkeypatch, native, tmp_path, {})

    def run_case(*args):
        """模拟测试通过。

        Args:
            args: 原测试参数。
        """
        return 0, tmp_path / "test.log", 1

    monkeypatch.setattr(native, "test_project", run_case)
    path = tmp_path / "a.cpp"
    path.write_text("bool f(){return true;}")
    options = dict(extended=True)
    args = (tmp_path, {"a.cpp": "cpp"}, options, tmp_path)
    assert native.cpp_mutation(*args)["generated"] == 1
    key = json.loads((tmp_path / "cpp-mutation.json").read_text())[0]["mutation_id"]
    options["equivalent_reviews"] = {key: dict(reviewer="tester", reason="示例复核")}
    validate_settings({"cpp-mutation": options})
    result = native.cpp_mutation(*args)
    assert (
        result["reviewed_equivalent"] == 1
        and result["status"] == "fail"
        and result["findings"]
    )
    path.write_text("bool f(){return false;}")
    assert native.cpp_mutation(*args)["stale_reviews"] == [key]
    with pytest.raises(ValueError):
        validate_settings({"cpp-mutation": dict(equivalent_reviews={key: {}})})
