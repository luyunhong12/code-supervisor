"""工程清单、证据变化和检查完整性回归测试。"""

import json
import sys

import pytest

from code_supervisor import cli, reporting
from code_supervisor.inventory import completeness


def review(tmp_path, monkeypatch, config):
    """运行一次真实检查并返回退出码和独立报告。

    Args:
        tmp_path: 工程目录。
        monkeypatch: 命令行参数替换器。
        config: 检查配置文本。
    """
    (tmp_path / "supervisor.toml").write_text(config)
    monkeypatch.setattr(
        sys, "argv", ["supervisor", "check", str(tmp_path), "--run-commands"]
    )
    code = cli.main()
    path = next(tmp_path.glob(".generated/supervisor/*/report.json"))
    return code, json.loads(path.read_text())


@pytest.mark.parametrize(
    "name", ["package.xml", "CMakeLists.txt", "a.yaml", "a.msg", "a.srv", "a.action"]
)
def test_project_change(tmp_path, monkeypatch, name):
    """构建、配置和接口在检查期间变化必须阻断。

    Args:
        tmp_path: 工程目录。
        monkeypatch: 参数替换器。
        name: 待改动文件。
    """
    (tmp_path / "a.py").write_text('"""模块。"""')
    (tmp_path / name).write_text("before")
    code, report = review(
        tmp_path,
        monkeypatch,
        f"""version=1
checks=["python-docs"]
[[commands]]
id="modify"
profile="quick"
argv=["{{python}}","-c","from pathlib import Path; Path('{name}').write_text('after')"]
""",
    )
    assert code == 2 and not report["source_unchanged"]
    assert report["changed_inputs"] == [name]


def test_inventory_scope(tmp_path, monkeypatch):
    """识别外部源码、排除项、未配置和缺少工具，网页转义路径。

    Args:
        tmp_path: 工程目录。
        monkeypatch: 参数替换器。
    """
    (tmp_path / "src").mkdir()
    (tmp_path / "src/a.py").write_text('"""模块。"""')
    (tmp_path / "src/ignore.py").write_text("")
    (tmp_path / "<b>.cpp").write_text("")
    (tmp_path / "linked").symlink_to(tmp_path)
    code, report = review(
        tmp_path,
        monkeypatch,
        """version=1
source=["src"]
exclude=["*ignore.py"]
checks=["python-docs","security"]
[[commands]]
id="missing"
profile="quick"
argv=["./does-not-exist"]
""",
    )
    assert code == 2
    inv = report["inventory"]
    assert inv["outside_source"] == ["<b>.cpp"]
    assert {"linked", "src/ignore.py"} <= set(inv["excluded"])
    states = report["completeness"]["states"]
    assert states["missing"] == "missing-tool"
    assert states["security"] == "not-run"
    assert states["cpp-docs"] == "not-configured"
    assert states["eslint"] == "not-applicable"
    assert report["completeness"]["completed"] == 1
    assert (
        "&lt;b&gt;"
        in next(tmp_path.glob(".generated/supervisor/*/report.html")).read_text()
    )


def test_manual_items():
    """接收者和待核查项分别统计。"""
    row = dict(
        id="parameter-docs",
        status="pass",
        exceptions=[dict(reason="人工复核"), dict(reason="接收者")],
    )
    result = completeness(
        dict(checks=["parameter-docs"], commands=[]),
        dict(inventory=dict(languages=["cpp"]), results=[row]),
    )
    assert len(result["manual_review"]) == 1


def test_probe_failure(tmp_path, monkeypatch):
    """外部环境提供的损坏程序必须报告来源和失败。

    Args:
        tmp_path: 临时目录。
        monkeypatch: 工具搜索路径替换器。
    """
    folder = tmp_path / ".generated"
    folder.mkdir()
    binary = folder / "broken"
    binary.write_text("#!/bin/sh\nexit 3\n")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    result = reporting.executable_info("broken", True)
    assert not result["available"] and result["warning"]


@pytest.mark.parametrize("valid", [True, False])
def test_ros_interfaces(tmp_path, valid):
    """校验接口登记、分隔符和构建依赖环。

    Args:
        tmp_path: 工作空间。
        valid: 是否生成有效包。
    """
    from code_supervisor.ros import ros_packages

    pkg = tmp_path / "src/demo"
    (pkg / "srv").mkdir(parents=True)
    dependency = "" if valid else "<depend>demo</depend>"
    (pkg / "package.xml").write_text(
        f"<package><name>demo</name><buildtool_depend>ament_cmake</buildtool_depend>{dependency}</package>"
    )
    name = "Demo" if valid else "Other"
    (pkg / "CMakeLists.txt").write_text(
        f'project(demo)\nrosidl_generate_interfaces(demo "srv/{name}.srv")'
    )
    (pkg / "srv/Demo.srv").write_text("---" if valid else "int32 x")
    result = ros_packages(tmp_path, {}, {}, tmp_path)
    assert result["status"] == ("pass" if valid else "fail")
    if not valid:
        assert {issue["rule"] for issue in result["findings"]} == {
            "ROS-CYCLE",
            "ROS-UNLISTED",
            "ROS-MISSING",
            "ROS-SECTIONS",
        }


@pytest.mark.parametrize(
    "body,expected",
    [
        ("<testcase/>", "pass"),
        ("", "error"),
        ("<testcase><skipped/></testcase>", "error"),
        ("<testcase><failure/></testcase>", "error"),
    ],
)
def test_junit_evidence(tmp_path, body, expected):
    """退出码零也要核对本次用例。

    Args:
        tmp_path: 临时目录。
        body: 测试用例文本。
        expected: 预期证据状态。
    """
    from code_supervisor.process import junit_result

    path = tmp_path / "tests.xml"
    path.write_text(f"<testsuite>{body}</testsuite>")
    result = dict(status="pass")
    junit_result(path, result)
    assert result["status"] == expected


def test_coverage_details():
    """空记录和未执行记录提供不同结论。"""
    from code_supervisor.native import coverage_details

    assert coverage_details([])["branches"] is None
    row = dict(
        file="demo.cpp",
        lines=[dict(line_number=3, count=0, branches=[dict(count=0), dict(count=1)])],
        functions=[dict(name="run", execution_count=0)],
    )
    result = coverage_details([row])
    assert result["branches"] == 50 and result["functions"] == 0
    assert result["uncovered_lines"][0]["line"] == 3


@pytest.mark.parametrize("limit,expected", [(3, 0), (1, 1)])
def test_stability_gate(tmp_path, monkeypatch, limit, expected):
    """多轮验收保留测量峰值并拦截超限。

    Args:
        tmp_path: 示例工程。
        monkeypatch: 入口参数替换器。
        limit: 项目指标上限。
        expected: 预期退出码。
    """
    (tmp_path / "measure.py").write_text("""import sys,json
from pathlib import Path
Path(sys.argv[1]).write_text(json.dumps(dict(checks=dict(ready=True),metrics=dict(delay=2))))
""")
    (tmp_path / "supervisor.toml").write_text(f"""version=1
checks=["stability"]
[settings.stability]
inputs=["measure.py"]
argv=["{{python}}","measure.py","{{report}}"]
report="result.json"
rounds=2
limits={{delay={limit}}}
""")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "supervisor",
            "check",
            str(tmp_path),
            "--profile",
            "stability",
            "--run-commands",
        ],
    )
    assert cli.main() == expected
    report = json.loads(
        next(tmp_path.glob(".generated/supervisor/*/report.json")).read_text()
    )
    assert report["results"][0]["metrics"]["delay"]["peak"] == 2
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "supervisor",
            "check",
            str(tmp_path),
            "--profile",
            "release",
            "--run-commands",
        ],
    )
    assert cli.main() == 2


@pytest.mark.parametrize(
    "extra,expected",
    [("", "pass"), ("    bogus: 5\n", "fail"), ("    port: true\n", "error")],
)
def test_parameter_mapping(tmp_path, extra, expected):
    """同一节点的参数类型、冗余键和重复键都应核对。

    Args:
        tmp_path: 示例工程。
        extra: 追加的参数。
        expected: 预期检查状态。
    """
    from code_supervisor.adapters import advanced_checks

    (tmp_path / "node.py").write_text("self.declare_parameter('port', 42)")
    (tmp_path / "node.yaml").write_text(
        "test:\n  ros__parameters:\n    port: 123\n" + extra
    )
    cfg = dict(
        checks=["ros2-parameters"],
        settings={
            "ros2-parameters": dict(source="node.py", config="node.yaml", node="test")
        },
    )
    result = advanced_checks(
        tmp_path, cfg, {"node.py": "python"}, tmp_path, "full", False
    )[0]
    assert result["status"] == expected


def test_dynamic_parameter(tmp_path):
    """动态生成参数名时报告不完整，已知类型错误仍保留。

    Args:
        tmp_path: 示例工程。
    """
    from code_supervisor.ros import ros_parameters

    (tmp_path / "node.cpp").write_text(
        'void run(){ setting("count", 1); setting(prefix+"value", 0); }'
    )
    (tmp_path / "node.yaml").write_text("test:\n  ros__parameters:\n    count: true\n")
    result = ros_parameters(
        tmp_path,
        {"node.cpp": "cpp"},
        dict(source="node.cpp", config="node.yaml", node="test", function="setting"),
        tmp_path,
    )
    assert result["status"] == "error" and result["exceptions"]
    assert result["findings"][0]["rule"] == "ROS-TYPE"
