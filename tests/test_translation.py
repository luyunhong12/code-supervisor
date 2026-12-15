"""验证混合源码、编译参数边界和预处理后的定位。"""

import json

import pytest

from code_supervisor.adapters import advanced_checks, validate_settings
from code_supervisor.cpp import parse_native
from code_supervisor.parameter_docs import cpp_parameters
from code_supervisor.translation import flags
from code_supervisor.tasks import CheckError


def review(root, entries, enabled=True):
    """构造本轮数据库和源文件，执行回调适配器。

    Args:
        root: 测试目录。
        entries: 编译参数条目。
        enabled: 是否允许运行预处理器。
    """
    (root / "main.cpp").write_text(
        '#include "helper.hpp"\nvoid start(){create_wall_timer(d, tick);}\n'
    )
    (root / "helper.hpp").write_text(
        "#ifdef ACTIVE\nvoid tick(){ WAIT(); }\n#else\nvoid tick(){}\n#endif\n"
    )
    (root / "commands.json").write_text(json.dumps(entries))
    name = "ros2-callbacks"
    settings = {name: dict(compile_database="commands.json")}
    validate_settings(settings)
    return advanced_checks(
        root,
        dict(checks=[name], settings=settings),
        {"main.cpp": "cpp", "helper.hpp": "cpp"},
        root,
        "full",
        enabled,
    )[0]


def test_c_language():
    """C 文件中合法的 C++ 关键字不应干扰函数参数检查。"""
    source = b"int convert(int template) { return template; }"
    tree, language = parse_native("file.c", source)
    assert language == "c" and not tree.root_node.has_error
    assert cpp_parameters(source, "file.c")[2]
    assert parse_native("file.h", source)[1] == "c"
    assert parse_native("file.cpp", source)[0].root_node.has_error


def test_expanded(tmp_path):
    """宏展开保留头文件和行号，数据库中的编译程序不会被调用。

    Args:
        tmp_path: 独立目录。
    """
    row = review(
        tmp_path,
        [
            dict(
                directory=".",
                file="main.cpp",
                command="nonexistent -I. -std=c++17 -DACTIVE '-DWAIT=future.wait' -c main.cpp -o original.o",
            )
        ],
    )
    assert row["status"] == "fail", row
    (issue,) = row["findings"]
    assert (issue["file"], issue["line"]) == ("helper.hpp", 2)
    assert row["compilation"]["raw_files"] == []
    assert not (tmp_path / "original.o").exists()


def test_inactive(tmp_path):
    """未生效的条件分支不会产生诊断。

    Args:
        tmp_path: 独立目录。
    """
    row = review(
        tmp_path,
        [dict(directory=".", file="main.cpp", arguments=["c++", "-c", "main.cpp"])],
    )
    assert row["status"] == "pass", row


def test_variant_conflict(tmp_path):
    """同一文件宏展开结果冲突时不能用最后一条覆盖。

    Args:
        tmp_path: 独立目录。
    """
    row = review(
        tmp_path,
        [
            dict(directory=".", file="main.cpp", arguments=["cc", flag, "main.cpp"])
            for flag in ("-DACTIVE", "-UACTIVE")
        ],
    )
    assert row["status"] == "error" and "变体" in row["reason"]


@pytest.mark.parametrize(
    "entries",
    [
        [],
        [{}],
        [dict(directory=".", file="other.cpp", command="cc other.cpp")],
        [
            dict(
                directory=".",
                file="main.cpp",
                command="cc -include missing.hpp main.cpp",
            )
        ],
    ],
)
def test_database_errors(tmp_path, entries):
    """无效或缺失的数据库证据必须阻断检查。

    Args:
        tmp_path: 独立目录。
        entries: 数据库输入。
    """
    assert review(tmp_path, entries)["status"] == "error"


def test_requires_execution(tmp_path):
    """没有命令授权时不能运行预处理器。

    Args:
        tmp_path: 独立目录。
    """
    assert review(tmp_path, [], False)["status"] == "not-run"
    with pytest.raises(ValueError):
        validate_settings({"ros2-callbacks": dict(compile_database=True)})


@pytest.mark.parametrize(
    "args",
    [
        ["-I.."],
        ["-include", "../h.h"],
        ["-Xclang"],
        ["@opts"],
        ["-Wp,-P"],
        ["-x", "unknown"],
        ["-fplugin=lib.so"],
    ],
)
def test_unsupported_options(tmp_path, args):
    """拒绝无法复现的参数，禁止越界头文件选项。

    Args:
        tmp_path: 独立目录。
        args: 不受支持的选项。
    """
    with pytest.raises((CheckError, ValueError)):
        flags(
            tmp_path, tmp_path, tmp_path / "a.c", dict(arguments=["cc", *args, "a.c"])
        )
