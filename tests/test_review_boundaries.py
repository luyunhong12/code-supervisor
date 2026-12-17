"""覆盖多模块检查、源码定位和运行时证据的边界输入。"""

import ast
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from code_supervisor import (
    acceptance,
    adapters,
    call_index,
    cli,
    native,
    reporting,
    ros_graph,
)
from code_supervisor.tasks import CheckError


def test_java_setting_dependencies():
    """逐项移除构建、契约和负载测试的必填参数。"""
    cases = {
        "java-http": dict(contract="service.json", frontend="ui"),
        "java-spring": dict(contract="service.json"),
        "java-vulnerabilities": dict(public_groups=["org.example"]),
        "java-messages": dict(dto="M.java", inputs=["src"], argv=["java"]),
        "java-schema": dict(dto="M.java", migrations=["a.sql"], table="records"),
        "load-test": dict(inputs=["src"], argv=["java"], workers=1, runs=1, p95_ms=1),
    }
    for name, options in cases.items():
        adapters.validate_settings({name: options})
        for key in options:
            if key != "frontend":
                with pytest.raises(ValueError):
                    adapters.validate_settings(
                        {name: {k: v for k, v in options.items() if k != key}}
                    )
            with pytest.raises(ValueError):
                adapters.validate_settings({name: {**options, key: None}})
    for name, changes in [
        ("java-http", dict(frontend=" ")),
        ("java-http", dict(contract="")),
        ("java-messages", dict(dto="M.txt")),
        ("java-schema", dict(migrations=[])),
        ("java-schema", dict(migrations=[" "])),
        ("java-schema", dict(columns=[])),
        ("java-schema", dict(columns={"a": ""})),
        ("java-schema", dict(columns={"a": 5})),
        ("java-schema", dict(response=" ")),
        ("load-test", dict(workers=0)),
        ("load-test", dict(workers=9, runs=9)),
        ("load-test", dict(runs=101)),
        ("load-test", dict(p95_ms=True)),
    ]:
        with pytest.raises(ValueError):
            adapters.validate_settings({name: {**cases[name], **changes}})


def test_recovery_timeline():
    """同时到达、零耗时、重叠和先后阶段的时长必须精确。"""

    def sample(start, detect, end):
        """构造以毫秒为单位的恢复记录。

        Args:
            start: 故障时刻。
            detect: 检出时刻。
            end: 恢复时刻。
        """
        return dict(fault_ms=start, detected_ms=detect, recovered_ms=end)

    for series in [
        [],
        [sample(-1, 1, 2)],
        [sample(2, 2, 4), sample(3, 4, 5)],
        [sample(1, 1, 1), sample(1, 2, 3)],
    ]:
        with pytest.raises(CheckError):
            acceptance.recovery_times({"recovery": {"s": series}}, {"s": 2}, [])
    assert acceptance.recovery_times(
        {"recovery": {"s": sample(0, 0, 0)}}, {"s": 0}, []
    ) == {"s": 0}
    assert acceptance.recovery_times(
        {"recovery": {"s": [sample(0, 1, 1), sample(1, 2, 2)]}}, {"s": 1}, []
    ) == {"s": 1}
    issues = []
    row = acceptance.recovery_evidence(
        dict(recovery={"s": [sample(0, 1, 4), sample(4, 4, 4)]}),
        dict(recovery_ms={"s": 3}, restore_ms={"s": 2}),
        issues,
    )
    assert row == dict(recovery_ms={"s": 4}, detection_ms={"s": 1}, restore_ms={"s": 3})
    assert [issue["line"] for issue in issues] == [1, 1]
    assert all("第 1 次" in issue["message"] for issue in issues)


def test_plc_clock_edges():
    """拒绝无观测、负时间、重复时间及非数值事件。"""
    links = {"a": dict(max_reconnect_ms=1, min_reconnects=1)}
    for rows in [
        None,
        [],
        [dict(at_ms=-0.5, state="ONLINE")],
        [dict(at_ms=True, state="ONLINE")],
        [dict(at_ms=0, state="ONLINE")] * 2,
    ]:
        with pytest.raises(CheckError):
            acceptance.plc_reconnects({"plc_links": {"a": rows}}, links, [])
    issues = []
    rows = [
        dict(at_ms=t, state=s)
        for t, s in [(0, "ONLINE"), (1, "TIMEOUT"), (3, "ONLINE")]
    ]
    assert acceptance.plc_reconnects({"plc_links": {"a": rows}}, links, issues)["a"][
        "reconnect_ms"
    ] == [2]
    assert issues[0]["line"] == 1


def test_callback_resolution(tmp_path):
    """包内相对导入、重绑定、无效动态调用与零深度队列。

    Args:
        tmp_path: 测试包目录。
    """
    (tmp_path / "p/q").mkdir(parents=True)
    (tmp_path / "p/q/__init__.py").write_text("from .impl import run")
    (tmp_path / "p/q/impl.py").write_text("def run(): pass")
    nested = call_index.PythonIndex(tmp_path, ["p/q/__init__.py", "p/q/impl.py"])
    assert nested.exported("p.q.run")[0] == "p.q.impl.run"
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/__init__.py").write_text("from .core import run")
    (tmp_path / "pkg/core.py").write_text("""def run(): pass
class A:
    @staticmethod
    def ok(): pass
    @property
    def prop(self): pass
    def plain(self): pass
    @staticmethod
    def bad(): pass
    bad = 1
    @staticmethod
    def imported(): pass
    from other import imported
""")
    idx = call_index.PythonIndex(tmp_path, ["pkg/__init__.py", "pkg/core.py"])
    assert idx.exported("pkg.run")[0] == "pkg.core.run"
    assert idx.exported("pkg.run")[1][0] == "pkg/core.py"
    assert idx.class_method("pkg.core.A.ok")[1]
    for name in ["prop", "plain", "bad", "imported", "absent"]:
        assert idx.class_method("pkg.core.A." + name)[1] is None
    for expr in [
        "other(self,'ok')",
        "a.getattr(self,'ok')",
        "getattr(other,'ok')",
        "getattr(self,0)",
        "getattr(self,'a.b')",
        "getattr(self,key)",
        "getattr(self,'ok',None)",
        "getattr(self,'ok',x=1)",
        "getattr(obj.self,'ok')",
    ]:
        assert idx.builtin_getattr(ast.parse(expr).body[0].value) is None
    assert (
        idx.builtin_getattr(ast.parse("getattr(self,'ok')").body[0].value) == "self.ok"
    )
    for files in [[], ["x.py", "x.py"], ["invalid"]]:
        with pytest.raises(CheckError):
            ros_graph.sources({"x.py": "python"}, {"files": files})
    assert ros_graph.python_qos(ast.Constant(value=0)) is None


def test_diagnostic_locations():
    """风险计数和默认位置不能因诊断缺失字段而偏移。"""
    report = dict(
        results=[
            dict(id="a", status="error", reason="broken"),
            dict(id="b", status="fail", reason="invalid"),
            dict(id="c", status="not-run"),
        ],
        completeness=dict(
            manual_review=[dict(check="d", reason="review")],
            states={"x": "not-configured", "y": "pass"},
        ),
    )
    report["risks"] = reporting.risk_list(report)
    assert [r["message"] for r in report["risks"]] == [
        "broken",
        "请先恢复检查并重新获取证据",
        "invalid",
        "review",
    ]
    assert report["risks"][-1]["line"] == 1
    assert reporting.risk_order(dict(priority="P0", check="a"))[-2:] == ("", 0)
    assert reporting.risk_order(dict(priority="P1", check="b", file="f", line=27))[
        -2:
    ] == ("f", 27)
    report["project_risk"] = reporting.project_risk(report)
    assert report["project_risk"]["candidates"] == ["x"]
    assert report["project_risk"]["checks"]["blocked"] == ["c"]
    assert "P2 0" in " ".join(reporting.risk_overview(report))


def test_java_version_gate(monkeypatch):
    """只接受有效的 JDK 版本和成功的命令输出。

    Args:
        monkeypatch: 替换外部工具。
    """
    monkeypatch.setattr(reporting, "tool", "/tools/".__add__)
    for tool, version, code, available in [
        ("java", "java 17", 0, True),
        ("javac", "javac 16", 0, False),
        ("java", "unknown", 0, False),
        ("java", "java 17", 1, False),
        ("other", "unknown", 0, True),
        ("java", "", 0, False),
    ]:
        monkeypatch.setattr(
            reporting.subprocess,
            "run",
            Mock(
                return_value=SimpleNamespace(
                    stdout=version.encode(), stderr=b"", returncode=code
                )
            ),
        )
        row = reporting.executable_info(tool, True)
        assert row["available"] is available and "warning" not in row
        if not version:
            assert row["reason"] == "版本查询没有有效输出"
    monkeypatch.setattr(reporting.subprocess, "run", Mock(side_effect=OSError("gone")))
    assert not reporting.executable_info("java", True)["available"]


def test_native_coverage_edges(tmp_path):
    """覆盖率不能重复行号、误算缺省计数或跟随链接包清单。

    Args:
        tmp_path: 临时工作区。
    """
    first = {"line_number": 1, "count": 1, "function_name": "a", "gcovr/md5": "abc"}
    assert native.merge_instances([{"line_number": 1}]) == [{"line_number": 1}]
    for change in [
        {"function_name": " "},
        {"gcovr/md5": None},
        {"count": True},
        {"gcovr/noncode": True},
        {"count": -1},
    ]:
        with pytest.raises(CheckError):
            native.merge_instances([first, {**first, "function_name": "b", **change}])
    for n in [0, True, 1.5]:
        with pytest.raises(CheckError):
            native.line_coverage([dict(file="a", lines=[dict(line_number=n, count=1)])])
    rows = [dict(file="a", lines=[dict(line_number=1), dict(line_number=2, count=1)])]
    assert native.line_coverage(rows) == 50
    (tmp_path / "real").write_text("<package><name>x</name></package>")
    (tmp_path / "package.xml").symlink_to("real")
    with pytest.raises(CheckError):
        native.package_coverage(tmp_path, rows, ["x"])
    for chain in ["M1 => M1", "M1 => M2 => M3", "M1 => unknown => M1"]:
        assert (
            native.lock_inversion("Cycle in lock order graph: " + chain, [])["cycle"]
            == []
        )
    text = "WARNING: ThreadSanitizer: data race\n"
    assert len(list(native.sanitizer_events("TSAN", text, []))) == 1
    assert not list(native.sanitizer_events("TSAN", "data race", []))


def test_colcon_incomplete_entries(tmp_path, monkeypatch):
    """无效目录或数据库字段缺失必须报错。

    Args:
        tmp_path: 隔离工作目录。
        monkeypatch: 模拟构建数据库输出。
    """
    work = tmp_path / "work"
    work.mkdir()
    options = {"colcon_packages": ["pkg"]}
    monkeypatch.setattr(native, "tool", str)
    entry = dict(file="a.cc", directory=".", command="cc")

    def write(*args):
        """写入待核对的数据库。

        Args:
            args: 构建工具参数。
        """
        folder = work / "build/pkg"
        folder.mkdir(parents=True)
        (folder / "compile_commands.json").write_text(json.dumps([entry]))

    monkeypatch.setattr(native, "run", write)
    for key in ("file", "directory", "command"):
        original = entry.pop(key)
        with pytest.raises(CheckError, match="条目不完整"):
            native.colcon_build(work, work, options, tmp_path, [])
        (work / "build").rename(work / key)
        entry[key] = original
    for path in [work / "missing", work]:
        if path == work:
            (work / "install").mkdir()
        with pytest.raises(CheckError, match="源码目录无效"):
            native.colcon_build(work, path, options, tmp_path, [])


def test_command_evidence(tmp_path, monkeypatch):
    """不接受旧 JUnit，并验证内置检查耗时按时间差记录。

    Args:
        tmp_path: 执行和报告目录。
        monkeypatch: 记录定时时钟。
    """
    item = dict(id="test", argv=["cmd", "{junit}"], timeout=1, finding_codes=[])
    (tmp_path / "test.junit.xml").touch()
    (row,) = cli.command_checks(tmp_path, dict(commands=[item]), "full", True, tmp_path)
    assert row["selected"] and row["status"] == "error" and "拒绝复用" in row["reason"]
    junit = tmp_path / "test.junit.xml"
    junit.unlink()
    junit.symlink_to("missing")
    (row,) = cli.command_checks(tmp_path, dict(commands=[item]), "full", True, tmp_path)
    assert "拒绝复用" in row["reason"]
    plain = dict(item, argv=["cmd"])
    monkeypatch.setattr(cli, "execute", Mock(return_value=dict(status="pass")))
    (row,) = cli.command_checks(
        tmp_path, dict(commands=[plain]), "full", True, tmp_path
    )
    assert row["status"] == "pass"
    monkeypatch.setattr(
        cli, "time", SimpleNamespace(monotonic=Mock(side_effect=[21, 25]))
    )
    monkeypatch.setattr(cli, "black_check", Mock(return_value={"status": "pass"}))
    (row,) = cli.builtin_checks(
        tmp_path, dict(checks=["black"]), {"a.py": "python"}, tmp_path
    )
    assert row["seconds"] == 4


def test_ambiguous_bindings(tmp_path):
    """同名模块、包内相对导入、多层作用域及条件分支均不能错误绑定。

    Args:
        tmp_path: 包目录。
    """
    (tmp_path / "p").mkdir()
    (tmp_path / "p/__init__.py").write_text("from .impl import run")
    (tmp_path / "p/impl.py").write_text("""def run(): pass
def wrapper(run):
    run()
    if ok: pass
    else: node.create_subscription(T,'t',items.append,1)
class A:
    @staticmethod
    def f(): pass
""")
    idx = call_index.PythonIndex(tmp_path, ["p/__init__.py", "p/impl.py"])
    assert "p.__init__" not in idx.modules
    assert idx.modules["p"] == ["p/__init__.py"]
    assert idx.imports[idx.trees["p/__init__.py"], "run"] == ["p.impl.run"]
    call = idx.trees["p/impl.py"].body[1].body[0].value
    assert idx.resolve("p/impl.py", call.func)[1] is None
    registration = idx.registrations[0][1]
    assert idx.list_callback(registration, registration.args[2]) is None
    idx.modules["p.impl.A"].append("p/impl.py")
    assert idx.class_method("p.impl.A.f")[1] is None


def test_malformed_clocks():
    """隔离重复起点、非法时间和空事件，避免不同原因互相遮盖。"""
    for events in [
        [],
        [dict(state="ONLINE", at_ms=-0.5)],
        [dict(state="ONLINE", at_ms=float("inf"))],
    ]:
        with pytest.raises(CheckError):
            acceptance.plc_reconnects(
                dict(plc_links=dict(p=events)),
                {"p": dict(max_reconnect_ms=2, min_reconnects=0)},
                [],
            )
    sample = dict(fault_ms=5, detected_ms=7, recovered_ms=10)
    assert acceptance.recovery_times(dict(recovery=dict(p=sample)), {"p": 10}, []) == {
        "p": 5
    }


def test_native_integrity(tmp_path, monkeypatch):
    """单包失败不能丢失其他包的测试证据，泄漏汇总之后的栈不属于分配点。

    Args:
        tmp_path: 工作目录。
        monkeypatch: 记录分包调用。
    """
    (tmp_path / "install").mkdir()
    (tmp_path / "install/local_setup.bash").touch()
    run = native.test_project
    single = Mock(return_value=(8, tmp_path / "test.log", 1))
    monkeypatch.setattr(native, "test_project", single)
    args = (
        tmp_path,
        tmp_path / "build",
        {"colcon_packages": ["one", "two"]},
        tmp_path,
        "tests",
    )
    with pytest.raises(CheckError, match="包测试失败"):
        run(*args)
    assert single.call_count == 2 and all(c.args[-1] for c in single.call_args_list)
    assert run(*args, accept_failure=True)[0] == 8
    (record,) = native.leak_records(
        "==22==ERROR: LeakSanitizer:\n #1 caller\nSUMMARY: detail\n #1 unrelated"
    )
    assert record["frames"] == ["caller"]
    for digest in ["", 5]:
        with pytest.raises(CheckError):
            native.merge_instances(
                [
                    {
                        "line_number": 1,
                        "function_name": n,
                        "gcovr/md5": digest,
                        "count": 0,
                    }
                    for n in ("a", "b")
                ]
            )


def test_doctor_modes(tmp_path, monkeypatch, capsys):
    """未识别构建、普通查询和编译器版本核查分别处理。

    Args:
        tmp_path: 没有构建入口的目录。
        monkeypatch: 使用确定的版本探针。
        capsys: 读取工具报告。
    """
    monkeypatch.setattr(
        reporting,
        "executable_info",
        Mock(return_value=dict(tool="cpp", available=True)),
    )
    gcov = Mock()
    monkeypatch.setattr(reporting, "verify_gcov", gcov)
    assert reporting.doctor("java", False, tmp_path) == 2
    assert json.loads(capsys.readouterr().out)[0]["available"] is False
    reporting.doctor("cpp", False)
    reporting.doctor("java", True)
    gcov.assert_not_called()
    reporting.doctor("cpp", True)
    gcov.assert_called_once()


def test_cli_dispatch_modes(tmp_path, monkeypatch, capsys):
    """命令转发保留工程、语言、版本核查开关和可读中文。

    Args:
        tmp_path: 项目目录。
        monkeypatch: 控制命令参数。
        capsys: 捕获打印内容。
    """

    def invoke(*args):
        """调用命令行。

        Args:
            args: 命令行参数。
        """
        monkeypatch.setattr("sys.argv", ["supervisor", *map(str, args)])
        return cli.main()

    probe = Mock(return_value=0)
    monkeypatch.setattr(cli, "doctor", probe)
    monkeypatch.setattr(cli, "frontend_doctor", probe)
    assert invoke("doctor", "--language", "java", "--verify") == 0
    probe.assert_called_with("java", verify=True)
    assert invoke("doctor", "--language", "vue", "--project", tmp_path) == 0
    probe.assert_called_with(tmp_path, "vue")
    monkeypatch.setattr(
        cli,
        "capability_catalog",
        lambda: [
            dict(
                id="检查",
                language="python",
                default_profile="full",
                command_gate="none",
                command_conditions=[],
                settings=[],
            )
        ],
    )
    assert invoke("capabilities", "--json") == 0
    assert "检查" in capsys.readouterr().out
    assert invoke("capabilities") == 0
    assert "python" in capsys.readouterr().out
    (tmp_path / "A.java").touch()
    assert invoke("vendor-hash", tmp_path) == 0
    assert invoke("init", tmp_path, "--language", "java") == 0
    assert "java-static" in (tmp_path / "supervisor.toml").read_text()


def test_batch_validation(tmp_path):
    """无授权、错误模式及零批量都必须提前中止。

    Args:
        tmp_path: 仅包含配置的目录。
    """
    (tmp_path / "supervisor.toml").write_text('version=1\nchecks=["mutator"]')
    for profile, allowed, count, reason in [
        ("full", True, 1, "变异分批"),
        ("deep", False, 1, "变异分批"),
        ("deep", True, 0, "正整数"),
        ("deep", True, 1, "拒绝空扫描"),
        ("deep", True, -1, "正整数"),
    ]:
        args = SimpleNamespace(
            project=tmp_path,
            config=None,
            output=None,
            profile=profile,
            run_commands=allowed,
            mutation_batch_size=count,
            resume_mutator=None,
        )
        with pytest.raises(ValueError, match=reason):
            cli.check(args)


def test_interface_only_scope(tmp_path):
    """纯接口目录缺少包清单或未运行对应模式都拒绝空扫描。

    Args:
        tmp_path: 空项目。
    """
    (tmp_path / "supervisor.toml").write_text(
        'version=1\nchecks=["ros2-packages"]\n[settings.ros2-packages]\npaths=["package.xml"]'
    )
    args = SimpleNamespace(
        project=tmp_path, config=None, output=None, profile="quick", run_commands=False
    )
    with pytest.raises(ValueError, match="未找到 ROS 包清单"):
        cli.check(args)
    (tmp_path / "package.xml").write_text("<package/>")
    with pytest.raises(ValueError, match="纯接口"):
        cli.check(args)


def test_coverage_summary(tmp_path):
    """缺少分支率展示未知，函数率保留精度。

    Args:
        tmp_path: 报告目录。
    """
    result = dict(
        id="cpp-coverage",
        status="pass",
        coverage=30,
        coverage_details=dict(
            branches=None, functions=42, uncovered_branch_lines=[], uncovered_lines=[]
        ),
    )
    report = dict(
        root=str(tmp_path),
        results=[result],
        files={},
        profile="full",
        exit_code=0,
        version="1",
    )
    cli.write_report(tmp_path, report)
    text = (tmp_path / "report.txt").read_text()
    assert "分支覆盖率 未知" in text and "函数覆盖率 42.00%" in text


def test_default_check_modes(tmp_path, monkeypatch):
    """默认不自动配置或强制全范围，报告目录冲突必须拒绝。

    Args:
        tmp_path: 包含额外源码的临时项目。
        monkeypatch: 固定报告标识。
    """
    args = SimpleNamespace(
        project=tmp_path, config=None, output=None, profile="quick", run_commands=False
    )
    (tmp_path / "a.py").touch()
    (tmp_path / "other.py").touch()
    with pytest.raises(FileNotFoundError):
        cli.check(args)
    config = tmp_path / "supervisor.toml"
    config.write_text(
        'version=1\nchecks=["python-docs"]\nsource=["a.py"]\n[required]\nquick=["java-build"]'
    )
    monkeypatch.setattr(cli, "toolchain_identity", Mock(return_value={}))
    assert cli.check(args) == 2
    base = tmp_path / ".generated/supervisor"
    result = json.loads(next(base.glob("*/report.json")).read_text())
    rows = {row["id"]: row for row in result["results"]}
    assert "scope" not in rows and "Maven" in rows["java-build"]["reason"]
    config.unlink()
    args.auto = True
    monkeypatch.setattr(cli, "datetime", Mock())
    cli.datetime.now.return_value.strftime.return_value = "stamp"
    monkeypatch.setattr(cli, "uuid", Mock())
    cli.uuid.uuid4.return_value.hex = "12345678"
    (base / "stamp-12345678").mkdir()
    with pytest.raises(FileExistsError):
        cli.check(args)
