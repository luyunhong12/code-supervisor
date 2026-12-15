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
    install_runner(monkeypatch, native, tmp_path, payload)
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
