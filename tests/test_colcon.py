"""多包工作空间构建、CTest 和覆盖率证据。"""

import json

import pytest

from code_supervisor import adapters, native
from code_supervisor.tasks import CheckError
from test_tool_contracts import install_runner


@pytest.mark.parametrize(
    "packages", [[], ["alpha", "alpha"], ["../outside"], ["--help"], "demo", [1]]
)
def test_invalid_packages(packages):
    """包名不能逃逸工作空间或形成额外选项。

    Args:
        packages: 非法目标列表。
    """
    with pytest.raises(ValueError):
        adapters.validate_settings({"cpp-build": dict(colcon_packages=packages)})


def test_build_packages(tmp_path, monkeypatch):
    """合并两个包的编译条目，同时保留同一翻译单元的不同参数。

    Args:
        tmp_path: 临时工程目录。
        monkeypatch: 工具边界替换器。
    """
    (tmp_path / "src").mkdir()
    options = dict(inputs=["src"], colcon_packages=["alpha", "beta"])
    (tmp_path / "src/main.cpp").write_text("int main(){}")
    entries = [
        dict(
            file="../../src/main.cpp",
            directory=".",
            command=f"g++ -DVALUE={v} --coverage",
        )
        for v in [1, 2]
    ]
    payload = {
        f"workspace/build/{pkg}/compile_commands.json": entries
        for pkg in options["colcon_packages"]
    }
    calls = install_runner(monkeypatch, native, tmp_path, payload)
    work, build = native.prepare(tmp_path, options, tmp_path, "--coverage -O0")
    assert build == work / "build"
    assert len(calls) == 1
    command = calls[0][0][0]
    assert command[:2] == ["/tool/colcon", "build"]
    assert "-DCMAKE_CXX_FLAGS=--coverage -O0" in command
    combined = json.loads((tmp_path / "compile_commands.json").read_text())
    assert len(combined) == 4
    assert [entry["directory"] for entry in combined] == [
        str(build / pkg) for pkg in ["alpha", "alpha", "beta", "beta"]
    ]
    assert combined[0]["command"] != combined[1]["command"]


@pytest.mark.parametrize(
    "second",
    [None, [], [{}], [dict(file="x.cpp", directory="../../..", command="g++")]],
)
def test_missing_database(tmp_path, monkeypatch, second):
    """第二个包没有可用的编译数据库时不得沿用第一个包的结果。

    Args:
        tmp_path: 模拟工作空间。
        monkeypatch: 工具替换器。
        second: 第二包的数据库。
    """
    payload = {
        "build/alpha/compile_commands.json": [
            dict(file="x.cpp", directory=".", command="g++")
        ]
    }
    if second is not None:
        payload["build/beta/compile_commands.json"] = second
    install_runner(monkeypatch, native, tmp_path, payload)
    with pytest.raises(CheckError, match="beta"):
        native.colcon_build(
            tmp_path, tmp_path, dict(colcon_packages=["alpha", "beta"]), tmp_path, []
        )


@pytest.mark.parametrize(
    "body",
    [
        "<testcase/>",
        "",
        "<testcase><skipped/></testcase>",
        '<testcase status="notrun"/>',
    ],
)
def test_package_tests(tmp_path, monkeypatch, body):
    """逐包拒绝空测试或跳过项，成功后保留测试总数和明细。

    Args:
        tmp_path: 模拟工作空间。
        monkeypatch: 运行器替换器。
        body: 第二个测试套件内容。
    """
    payload = {
        "ctest-alpha.xml": "<testsuite><testcase/></testsuite>",
        "ctest-beta.xml": f"<testsuite>{body}</testsuite>",
    }
    (tmp_path / "install").mkdir()
    setup = tmp_path / "install/local_setup.bash"
    setup.touch()
    calls = install_runner(monkeypatch, native, tmp_path, payload)
    args = (
        tmp_path,
        tmp_path / "build",
        dict(colcon_packages=["alpha", "beta"]),
        tmp_path,
        "ctest",
    )
    if body != "<testcase/>":
        with pytest.raises(CheckError):
            native.test_project(*args)
    else:
        code, log, count = native.test_project(*args)
        assert all(call[0][0][6:8] == [str(setup), "/tool/ctest"] for call in calls)
        assert (code, count) == (0, 2)
        assert set(json.loads(log.read_text())) == {"alpha", "beta"}


def test_package_coverage(tmp_path):
    """汇总覆盖率按可执行行加权，缺包记录不计为零或通过。

    Args:
        tmp_path: 包目录。
    """
    packages = ["alpha", "beta"]
    for name in packages:
        folder = tmp_path / name
        folder.mkdir()
        (folder / "package.xml").write_text(f"<package><name>{name}</name></package>")
    rows = [
        dict(file="alpha/x.cpp", lines=[dict(count=0)]),
        dict(file="beta/x.cpp", lines=[dict(count=1)] * 3),
    ]
    assert native.package_coverage(tmp_path, rows, packages) == {
        "alpha": 0,
        "beta": 100,
    }
    assert native.line_coverage(rows) == 75
    with pytest.raises(CheckError, match="beta"):
        native.package_coverage(tmp_path, rows[:1], packages)


def test_missing_workspace_setup(tmp_path):
    """未生成工作区环境时拒绝使用宿主机同名包运行测试。

    Args:
        tmp_path: 新建工作空间目录。
    """
    with pytest.raises(CheckError, match="local_setup"):
        native.test_project(
            tmp_path,
            tmp_path / "build",
            dict(colcon_packages=["one"]),
            tmp_path,
            "tests",
        )


def test_template_instances():
    """有摘要的不同模板实例共用物理行，重复实例仍须报错。"""
    first = {
        "line_number": 1,
        "count": 0,
        "function_name": "f<int>",
        "gcovr/md5": "x",
        "branches": [dict(count=0)],
    }
    second = dict(first, count=3, function_name="f<long>", branches=[dict(count=2)])
    rows = [dict(file="f.cpp", lines=native.merge_instances([first, second]))]
    assert len(rows[0]["lines"]) == 1 and native.line_coverage(rows) == 100
    assert native.coverage_details(rows)["branches"] == 50
    for bad in [first, dict(second, **{"gcovr/md5": "other"}), dict(second, count=-1)]:
        with pytest.raises(CheckError):
            native.merge_instances([first, bad])


def test_gcovr_demangled():
    """新版 gcovr 只提供解码后的函数名，未执行函数仍须列入盲区。"""
    row = dict(
        file="a.cpp",
        lines=[],
        functions=[dict(demangled_name="a()", execution_count=0)],
    )
    assert native.coverage_details([row])["uncovered_functions"] == [
        dict(file="a.cpp", name="a()")
    ]


def test_target_scope(tmp_path, monkeypatch):
    """仅目标包插桩时仍需验证编译证据。

    Args:
        tmp_path: 临时工程。
        monkeypatch: 编译命令替身。
    """
    (tmp_path / "src").mkdir()
    (tmp_path / "src/node.cpp").touch()
    options = dict(
        inputs=["src"],
        colcon_packages=["driver"],
        files=["src/node.cpp"],
        instrumentation_scope="targets",
    )
    adapters.validate_settings({"cpp-sanitizers": options})
    with pytest.raises(ValueError):
        adapters.validate_settings({"cpp-sanitizers": dict(options, files=[])})
    payload = {
        "workspace/build/driver/compile_commands.json": [
            dict(
                file="../../src/node.cpp",
                directory=".",
                command="g++ -fsanitize=address,undefined",
            )
        ]
    }
    calls = install_runner(monkeypatch, native, tmp_path, payload)
    native.prepare(tmp_path, options, tmp_path, "-fsanitize=address,undefined")
    cmd = calls[0][0][0]
    assert any(arg.startswith("-DCMAKE_PROJECT_driver_INCLUDE=") for arg in cmd)
    assert not any(arg.startswith("-DCMAKE_CXX_FLAGS=") for arg in cmd)
    assert "add_link_options" in (tmp_path / "sanitizer-targets.cmake").read_text()


def test_leak_pid():
    """保留分进程泄漏证据，拦截器故障仍判执行错误。"""
    message = "==3==ERROR: LeakSanitizer: leak\nDirect leak of 42 byte(s) in 2 object(s) allocated from:\n #1 PyObject_Malloc\nSUMMARY: AddressSanitizer: 42 byte(s) leaked\n"
    result = native.leak_records(message + message.replace("==3==", "==4=="))
    assert [r["pid"] for r in result] == [3, 4]
    assert result[0]["bytes"] == 42 and result[1]["frames"] == ["PyObject_Malloc"]
    assert "ASAN-INIT" in native.runtime_problems(
        "AddressSanitizer: CHECK failed: asan_interceptors.cpp"
    )


def test_leak_case(tmp_path):
    """控制台与测试日志重复的同一进程仅计一次。

    Args:
        tmp_path: 临时证据目录。
    """
    message = "==45==ERROR: LeakSanitizer: detected memory leaks\nIndirect leak of 10 byte(s) in 1 object(s)"
    junit = tmp_path / "a.xml"
    junit.write_text(
        f'<testsuite><testcase name="probe"><system-err>{message}</system-err></testcase></testsuite>'
    )
    native.verify_runtime(tmp_path, "test", message, junit)
    records = json.loads((tmp_path / "test-leaks.json").read_text())
    assert (
        len(records) == 1
        and records[0]["case"] == "probe"
        and records[0]["bytes"] == 10
    )


def test_branch_plan():
    """普通与异常分支分列，保留未命中的索引且不遗漏未执行行。"""
    rows = [
        dict(
            file="driver.cpp",
            lines=[
                dict(
                    line_number=1,
                    count=9,
                    branches=[dict(count=1), dict(count=0, throw=True), dict(count=0)],
                ),
                dict(line_number=2, count=0, branches=[dict(count=0), dict(count=0)]),
                dict(line_number=3, count=1, branches=[dict(count=1)]),
                {"gcovr/noncode": True, "branches": [dict(count=0)]},
            ],
        )
    ]
    plan = native.branch_plan(rows)
    assert [(r["kind"], r["line"], r["indices"]) for r in plan] == [
        ("unreached", 2, [0, 1]),
        ("partial", 1, [2]),
        ("exception", 1, [1]),
    ]
    assert sum(r["missing"] for r in plan) == len(
        native.coverage_details(rows)["uncovered_branches"]
    )
    assert native.branch_plan([]) == []


def test_leak_breakdown():
    """分别跟踪直接和间接分配，截断时不能把缺失的数量当成零。"""
    header = "==17==ERROR: LeakSanitizer: detected memory leaks\n"
    body = "Direct leak of 10 byte(s) in 1 object(s)\nIndirect leak of 20 byte(s) in 2 object(s)\n"
    summary = "SUMMARY: AddressSanitizer: 30 byte(s) leaked in 3 allocation(s).\n"
    record, partial, unknown = native.leak_records(
        header + body + summary + header + summary + header
    )
    assert record["allocations"] == [
        dict(kind="direct", bytes=10, objects=1),
        dict(kind="indirect", bytes=20, objects=2),
    ]
    assert record["details_match_summary"] is True
    assert partial["bytes"] == 30 and partial["objects"] == 3
    assert partial["details_match_summary"] is False
    assert unknown["bytes"] is None and unknown["objects"] is None
    mismatch = native.leak_records(header + body + summary.replace("30", "40"))[0]
    assert mismatch["details_match_summary"] is False and mismatch["bytes"] == 40
