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
