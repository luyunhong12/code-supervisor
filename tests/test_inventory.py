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


@pytest.mark.parametrize(
    "filename,source,used",
    [
        (
            "a.py",
            "node.declare_parameter(name='port',value=1)\nx=node.get_parameter('port').value",
            True,
        ),
        ("a.py", "node.declare_parameter('port',1)\nnode.get_parameter('port')", False),
        ("a.py", "x=node.declare_parameter('port',1).value", True),
        (
            "a.cpp",
            'void init(){declare_parameter<int>("port",1);get_parameter("port",port);}',
            True,
        ),
        ("a.cpp", 'void init(){declare_parameter("port",1);}', False),
        ("a.cpp", 'void init(){int x=declare_parameter("port",1);}', True),
    ],
)
def test_parameter_reads(tmp_path, filename, source, used):
    """验证参数覆盖记录和可选的使用要求。

    Args:
        tmp_path: 临时目录。
        filename: 节点文件。
        source: 节点源码。
        used: 是否存在返回值使用证据。
    """
    from code_supervisor.adapters import advanced_checks, validate_settings

    (tmp_path / filename).write_text(source)
    (tmp_path / "config.yaml").write_text("node:\n  ros__parameters:\n    port: 2\n")
    name = "ros2-parameters"
    settings = {
        name: dict(
            source=filename, config="config.yaml", node="node", require_usage=True
        )
    }
    validate_settings(settings)
    row = advanced_checks(
        tmp_path,
        dict(checks=[name], settings=settings),
        {filename: "cpp" if filename.endswith(".cpp") else "python"},
        tmp_path,
        "full",
        False,
    )[0]
    assert row["status"] == ("pass" if used else "fail"), row
    data = json.loads((tmp_path / name / "parameters.json").read_text())
    assert data["overridden_defaults"] == ["port"]
    assert data["without_usage"] == ([] if used else ["port"])
    assert [item["rule"] for item in row["findings"]] == (
        [] if used else ["ROS-UNUSED"]
    )


def test_coverage_denominators():
    """合成状态与未执行项不能增加已完成计数，空源清单不报告百分百。"""
    report = dict(
        inventory=dict(languages=[], outside_source=[]),
        results=[
            dict(id="a", status="fail"),
            dict(id="b", status="not-run"),
            dict(id="snapshot", status="pass"),
        ],
    )
    data = completeness(dict(checks=[], commands=[dict(id="a"), dict(id="b")]), report)
    assert data["coverage"]["configured_checks"] == dict(covered=1, total=2, percent=50)
    assert data["coverage"]["source_files"]["percent"] is None


def test_scope_groups(tmp_path, monkeypatch, capsys):
    """按目录和语言汇总范围外文件，排除显式忽略项。

    Args:
        tmp_path: 工程目录。
        monkeypatch: 命令行替换器。
        capsys: 标准输出捕获器。
    """
    (tmp_path / "main.py").write_text('"""模块。"""')
    (tmp_path / "other").mkdir()
    for name in ["test.py", "other/a.cpp", "other/b.h", "other/skip.cpp", "other/x.py"]:
        (tmp_path / name).touch()
    code, report = review(
        tmp_path,
        monkeypatch,
        'version=1\nsource=["main.py"]\nchecks=["python-docs"]\nexclude=["other/skip.cpp"]',
    )
    assert code == 0
    assert report["inventory"]["scope_gaps"] == [
        dict(directory=".", language="python", count=1, example="test.py"),
        dict(directory="other", language="cpp", count=2, example="other/a.cpp"),
        dict(directory="other", language="python", count=1, example="other/x.py"),
    ]
    assert "范围外 'other'  cpp 2 个" in capsys.readouterr().out


def test_recommendations(tmp_path, monkeypatch):
    """仅推荐未配置且有证据支持的规则，范围外 C++ 不触发线程建议。

    Args:
        tmp_path: 工程目录。
        monkeypatch: 命令行替换器。
    """
    (tmp_path / "app.py").write_text('"""入口。"""')
    (tmp_path / "package.xml").touch()
    (tmp_path / "external").mkdir()
    (tmp_path / "external/lib.cpp").touch()
    code, report = review(
        tmp_path,
        monkeypatch,
        'version=1\nsource=["app.py"]\nchecks=["python-docs","python-cleanup"]',
    )
    assert code == 0
    hints = {row["check"]: row for row in report["completeness"]["recommendations"]}
    assert set(hints) == {
        "ros2-packages",
        "ros2-callbacks",
        "python-lock-order",
        "third-party",
    }
    assert hints["ros2-packages"]["profile"] == "full"
    assert not hints["third-party"]["requires_commands"]


def test_project_risk_groups(tmp_path):
    """执行问题、未选模式、例外和待核对项分别保留。

    Args:
        tmp_path: 测试报告目录。
    """
    report = dict(
        root=str(tmp_path),
        version="test",
        profile="quick",
        files={},
        exit_code=2,
        results=[
            dict(id="format", status="pass"),
            dict(id="tests", status="not-run", selected=True),
            dict(id="deep", status="not-run", selected=False),
            dict(id="build", status="error"),
            dict(
                id="old",
                status="fail",
                gate_status="pass",
                findings=[
                    dict(
                        file="a.py",
                        line=2,
                        message="已登记",
                        rule="X",
                        exception=dict(reason="已核实"),
                    )
                ],
            ),
            dict(
                id="race",
                status="fail",
                findings=[dict(file="a.cpp", line=2, message="并发写入", rule="TSAN")],
            ),
        ],
    )
    cli.write_report(tmp_path, report)
    risk = json.loads((tmp_path / "report.json").read_text())["project_risk"]
    assert risk["checks"] == dict(
        passed=["format"],
        failed=["old", "race"],
        errors=["build"],
        blocked=["tests"],
        deferred=["deep"],
        inapplicable=[],
    )
    assert risk["priorities"] == {"P0": 2, "P1": 1, "P3": 1}
    assert risk["manual"] == 1 and risk["accepted_failures"] == ["old"]
    summary = (tmp_path / "risk-summary.txt").read_text()
    assert "应执行但未执行 1 项  tests" in summary and "并发写入" in summary


def test_capability_catalog(monkeypatch, capsys):
    """检查注册信息与命令清单双向一致，条件授权单独标识。

    Args:
        monkeypatch: 命令行替换器。
        capsys: 标准输出捕获器。
    """
    from code_supervisor.adapters import REGISTRY
    from code_supervisor.config import CHECKS

    monkeypatch.setattr(sys, "argv", ["supervisor", "capabilities", "--json"])
    assert cli.main() == 0
    entries = json.loads(capsys.readouterr().out)
    assert [item["id"] for item in entries] == sorted(CHECKS | REGISTRY.keys())
    catalog = {item["id"]: item for item in entries}
    assert catalog["ros2-callbacks"]["command_conditions"] == ["compile_database"]
    assert catalog["parameter-docs"]["command_conditions"] == ["javascript"]
    assert catalog["cpp-thread"]["command_gate"] == "required"
    assert catalog["black"]["settings"] == []
    assert "ros_flows" in catalog["stability"]["settings"]
    monkeypatch.setattr(sys, "argv", ["supervisor", "capabilities"])
    assert cli.main() == 0
    assert "按条件(compile_database)" in capsys.readouterr().out


@pytest.mark.parametrize("count", [0, 1, 2])
def test_result_cardinality(tmp_path, monkeypatch, count):
    """模拟适配器遗漏和重复返回，核对门禁和完成率。

    Args:
        tmp_path: 临时项目。
        monkeypatch: 模拟执行器。
        count: 实际结果条数。
    """
    (tmp_path / "a.py").write_text('"""模块。"""')

    def simulated(*args):
        """按指定数量生成结果。

        Args:
            args: 内置执行器原始参数。
        """
        return [dict(id="python-docs", status="pass") for _ in range(count)]

    monkeypatch.setattr(cli, "builtin_checks", simulated)
    code, report = review(
        tmp_path, monkeypatch, 'version=1\nsource=["a.py"]\nchecks=["python-docs"]'
    )
    assert code == (0 if count == 1 else 2)
    assert report["completeness"]["completed"] == int(count == 1)
    if count != 1:
        assert report["results"][-1]["result_count"] == count


@pytest.mark.parametrize("name", ["resource-monitor", "acceptance", "stability"])
def test_recovery_evidence(name):
    """恢复时限只认可配置了时限且实际完成的检查。

    Args:
        name: 提供恢复证据的检查。
    """
    cfg = dict(
        checks=[name], commands=[], settings={name: dict(recovery_ms={"pause": 20})}
    )
    for status in ("pass", "fail", "error", "not-run"):
        report = dict(
            inventory=dict(languages=[]), results=[dict(id=name, status=status)]
        )
        gaps = completeness(cfg, report)["runtime_gaps"]
        assert ("故障恢复时限" in gaps) == (status in {"error", "not-run"})


def test_module_dashboard(tmp_path):
    """最近模块归属、空目录、HTML 转义和历史差异。

    Args:
        tmp_path: 使用独立项目名称。
    """
    from code_supervisor.dashboard import module_plan, overview
    from code_supervisor.reporting import module_changes

    report = dict(
        root=str(tmp_path),
        profile="full",
        exit_code=2,
        results=[],
        files={"api/src/F.java": "java", "ui/<bad>/main.ts": "javascript"},
        inventory=dict(
            build_files=[
                "api/pom.xml",
                "ui/<bad>/package.json",
                "empty/CMakeLists.txt",
            ],
            package_manifests=[],
            feature_hints=["sql"],
        ),
        completeness=dict(states={"java-static": "pass"}),
    )
    report["module_plan"] = module_plan(report)
    api, empty, ui = report["module_plan"]
    assert api["sources"] == {"java": 1}
    assert "java-schema" in api["project_checks"]
    assert not empty["sources"]
    assert ui["directory"] == "ui/<bad>"
    page = overview(report)
    assert "<bad>" not in page and "&lt;bad&gt;" in page
    new = dict(report, module_plan=[empty, dict(ui, sources={})])
    assert module_changes(report, new) == dict(
        removed=["api"], changed=["ui/<bad>"], added=[]
    )
    assert module_changes(report, dict(new, root="other")) is None
