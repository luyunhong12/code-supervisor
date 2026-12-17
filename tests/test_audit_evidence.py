"""检查跨模块证据、输入范围和外部命令的失败边界。"""

import ast
import json
import runpy
from pathlib import Path
from unittest.mock import Mock

import pytest

from code_supervisor import (
    adapters,
    cleanup,
    cpp_flow,
    http_contracts,
    inventory,
    java_testing,
    native,
    process,
    quality,
    reporting,
    ros,
    ros_graph,
    schema,
    telemetry,
    translation,
    twin_assets,
)
from code_supervisor.java.project import production_modules
from code_supervisor.tasks import CheckError


def test_java_projection(tmp_path, monkeypatch):
    """生产代码、测试代码和非标准路径使用不同的判定。

    Args:
        tmp_path: 临时工程。
        monkeypatch: 记录 Maven 入口参数。
    """
    main = "src/main/java/A.java"
    test = "src/test/java/T.java"
    files = {main: "java", test: "java"}
    with pytest.raises(CheckError, match="标准生产"):
        production_modules(tmp_path, files, dict(files=[test]))
    assert production_modules(tmp_path, files, {}) == {Path("."): {main}}
    with pytest.raises(CheckError):
        production_modules(tmp_path, {"A.java": "java"}, {})
    (tmp_path / "pom.xml").touch()
    output = tmp_path / "out"
    output.mkdir()
    execute = Mock(return_value=dict(status="error"))
    monkeypatch.setattr(java_testing, "execute", execute)
    work, result = java_testing.run_maven(
        tmp_path, dict(inputs=["pom.xml"]), output, ["verify"]
    )
    assert result["status"] == "error"
    execute.assert_called_once_with(
        ["mvn", "-B", "-ntp", "verify"],
        work,
        output / "maven.log",
        900,
        finding_codes=(),
    )
    assert schema.matches("Double", "REAL")
    assert not schema.matches("Object", "REAL")
    assert not schema.matches("Double", "CHAR")


def test_service_calls(tmp_path, monkeypatch):
    """必须解析选中的所有脚本并核对实际请求，拒绝无调用证据的成功返回。

    Args:
        tmp_path: 前端目录及检查输出。
        monkeypatch: 使用固定的路由和解析证据。
    """
    files = {"a.js": "javascript", "A.java": "java"}
    args = (tmp_path, files, {}, tmp_path)
    monkeypatch.setattr(
        http_contracts, "spring", Mock(return_value=dict(status="pass", endpoints=[]))
    )
    monkeypatch.setattr(http_contracts, "routing", Mock(return_value=[]))
    monkeypatch.setattr(
        http_contracts, "execute", Mock(return_value=dict(status="pass"))
    )
    report = tmp_path / "requests.json"
    for rows in [[], [dict(file="a.js", calls=[])]]:
        report.write_text(json.dumps(rows))
        with pytest.raises(CheckError):
            http_contracts.http(*args)
    call = dict(path="/missing", verb="GET", line=5, params=[])
    report.write_text(json.dumps([dict(file="a.js", calls=[call])]))
    result = http_contracts.http(*args)
    assert result["status"] == "fail" and result["findings"][0]["line"] == 5
    with pytest.raises(CheckError):
        http_contracts.http(tmp_path, files, dict(frontend="absent"), tmp_path)
    with pytest.raises(CheckError):
        http_contracts.http(tmp_path, {}, {}, tmp_path)


def test_message_observation(tmp_path, monkeypatch):
    """用真实子进程校验本轮标识和跨语言的大整数边界。

    Args:
        tmp_path: 临时运行目录。
        monkeypatch: 提供已提取的 DTO 字段。
    """
    monkeypatch.setattr(telemetry, "workspace", Mock(return_value=tmp_path))
    monkeypatch.setattr(telemetry, "dto_fields", Mock(return_value={"id": "long"}))
    code = """import json,sys
frame=[{"id":2**53}]
with open(sys.argv[2],"w") as stream:
    json.dump(dict(run_id=sys.argv[1],emitted=frame,received=frame),stream)
"""
    options = dict(dto="A.java", argv=["{python}", "-c", code, "{run_id}", "{report}"])
    with pytest.raises(CheckError):
        telemetry.messages(tmp_path, {}, options, tmp_path)
    for suffix in ["\n", "\r"]:
        with pytest.raises(CheckError, match="扫描范围"):
            telemetry.messages(
                tmp_path,
                {"A" + suffix: "java"},
                dict(options, dto="A" + suffix),
                tmp_path,
            )
    result = telemetry.messages(tmp_path, {"A.java": "java"}, options, tmp_path)
    assert result["status"] == "fail" and result["findings"]


def test_embedded_views(tmp_path):
    """内嵌纹理必须非空且视图索引不能越界。

    Args:
        tmp_path: 模型文件目录。
    """
    path = tmp_path / "model.gltf"
    uri = "data:application/octet-stream;base64,YQ=="
    model = dict(
        asset=dict(version="2.0"),
        buffers=[dict(uri=uri, byteLength=1)],
        bufferViews=[dict(buffer=0, byteLength=1)],
    )
    for image, valid in [
        (dict(uri=uri), True),
        (dict(bufferView=0), True),
        (dict(bufferView=1), False),
        (dict(bufferView=-1), False),
        (dict(bufferView=False), False),
        (dict(uri="data:;base64,YQ==!"), False),
        (dict(uri="data:,raw"), False),
        (dict(uri="data:;base64,"), False),
    ]:
        path.write_text(json.dumps(dict(model, images=[image])))
        if valid:
            twin_assets.check_model(tmp_path, path)
        else:
            with pytest.raises(ValueError):
                twin_assets.check_model(tmp_path, path)


def test_cpp_resolution(tmp_path, monkeypatch):
    """核对预处理参数、跨命名空间查找及编译数据库位置。

    Args:
        tmp_path: 构建目录。
        monkeypatch: 记录消毒器选择的编译数据库。
    """
    path = tmp_path / "main.cc"
    path.touch()
    entry = dict(arguments=["cc", "-D", "X=1", "-U", "Y", "main.cc"])
    assert translation.flags(tmp_path, tmp_path, path, entry) == (
        "c++",
        ["-DX=1", "-UY"],
    )
    args = ("ns::A", "b.run", {("ns::A", "b"): ["B"]})
    assert cpp_flow.member_call(*args, {"B::run": [1]}) == 1
    assert cpp_flow.member_call(*args, {}) is None
    functions = Mock()
    functions.get.side_effect = [[], [1]]
    assert (
        cpp_flow.member_call(
            "top::ns::A", "b.run", {("top::ns::A", "b"): ["B"]}, functions
        )
        == 1
    )
    assert [entry.args[0] for entry in functions.get.call_args_list] == [
        "top::ns::B::run",
        "top::B::run",
    ]
    assert cpp_flow.member_call(*args, {"B::run": [1, 2]}) is None
    build = tmp_path / "build"
    monkeypatch.setattr(native, "prepare", Mock(return_value=(tmp_path, build)))
    manifest = Mock(side_effect=CheckError("database"))
    monkeypatch.setattr(native, "sanitizer_manifest", manifest)
    for packages, folder in [([], build), (["pkg"], tmp_path)]:
        with pytest.raises(CheckError, match="database"):
            native.sanitizers(
                tmp_path,
                {"main.cc": "cpp"},
                dict(files=["main.cc"], colcon_packages=packages),
                tmp_path,
            )
        assert manifest.call_args.args[1] == folder / "compile_commands.json"


def test_ros_structure(tmp_path):
    """报告清单、项目名及启动入口错误，保留布尔默认值。

    Args:
        tmp_path: ROS 工作空间。
    """
    for name in ["missing", "wrong", "duplicate"]:
        folder = tmp_path / "src" / name
        folder.mkdir(parents=True)
        pkg = "missing" if name == "duplicate" else name
        (folder / "package.xml").write_text(
            f"<package><name>{pkg}</name><buildtool_depend>ament_cmake</buildtool_depend></package>"
        )
    (folder.parent / "wrong/CMakeLists.txt").write_text("project(other)")
    result = ros.ros_packages(tmp_path, {}, {}, tmp_path)
    assert all(r["line"] == 1 for r in result["findings"])
    assert {"ROS-NAME", "ROS-CMAKE", "ROS-PROJECT"} <= {
        row["rule"] for row in result["findings"]
    }
    (tmp_path / "empty.launch.py").touch()
    result = ros_graph.launch(tmp_path, {"empty.launch.py": "python"}, {}, tmp_path)
    assert result["findings"][0]["line"] == 1
    assert result["findings"][0]["rule"] == "ROS-LAUNCH-ENTRY"
    for value in [True, False]:
        path = tmp_path / "a.cpp"
        path.write_text(
            'void f(){declare_parameter("enabled",' + str(value).lower() + ");}"
        )
        assert list(ros.declarations(path, "declare_parameter", {}))[0][2] is value
    adapters.validate_settings(
        {"ros2-packages": dict(interface_baseline="interfaces.json")}
    )
    with pytest.raises(ValueError, match="interface_baseline"):
        adapters.validate_settings({"ros2-packages": dict(interface_baseline=" ")})


def test_incomplete_evidence(tmp_path, monkeypatch):
    """不完整的复核、信号、日志和作用域证据不得悄悄通过。

    Args:
        tmp_path: 临时证据目录。
        monkeypatch: 模拟未知信号退出。
    """
    assert cleanup.protected(ast.parse("with f: pass").body[0], "f")
    assert not cleanup.protected(ast.parse("try: pass\nfinally: pass").body[0], "f")
    child = Mock()
    child.wait.return_value = -999
    monkeypatch.setattr(process.subprocess, "Popen", Mock(return_value=child))
    assert (
        process.execute(["tool"], tmp_path, tmp_path / "log")["signal"] == "signal 999"
    )
    assert not quality.restore_mutant(
        {}, dict(log=str(tmp_path / "absent")), tmp_path / "copy"
    )
    gap = dict(directory="a", language="java", count=1, example="A.java")
    report = dict(
        inventory=dict(
            languages=[],
            package_manifests=[],
            input_hashes={},
            outside_source=[],
            scope_gaps=[gap] * 11,
        ),
        completeness=dict(states={}, configured=1, completed=0, manual_review=[]),
        profile="full",
        exit_code=2,
        results=[dict(id="tests", status="not-run")],
    )
    assert any("其余 1 组" in line for line in inventory.summary_lines(report))
    review = reporting.repair_review(
        report,
        report,
        dict(snapshots_valid=True, scope_changed=False, unverified=[], resolved=[]),
    )
    assert "修复后未完成 tests" in review["reasons"]
    source = tmp_path / "frontend-demo"
    source.mkdir()
    verify = runpy.run_path(
        str(Path(__file__).parents[1] / "scripts/verify_example_reports.py")
    )
    with pytest.raises(CheckError, match="唯一"):
        verify["verify_demo"](source, tmp_path, tmp_path)


def test_loopback_sequence(tmp_path, monkeypatch, capsys):
    """模拟 ROS 进程握手、发送顺序、接收回调与节点清理。

    Args:
        tmp_path: 报告目录。
        monkeypatch: 注入本机通信接口。
        capsys: 捕获发布者的标识清单。
    """
    import sys
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    probe = runpy.run_path(
        str(Path(__file__).parents[1] / "scripts/ros_loopback/ros_loopback_probe.py")
    )
    env = probe["main"].__globals__
    api = Mock()
    node = api.create_node.return_value
    publisher = node.create_publisher.return_value
    publisher.get_subscription_count.side_effect = [0, 1, 1]
    monkeypatch.setitem(sys.modules, "rclpy", api)
    monkeypatch.setitem(sys.modules, "rclpy.executors", Mock())
    monkeypatch.setitem(
        sys.modules, "std_msgs.msg", SimpleNamespace(String=SimpleNamespace)
    )
    monkeypatch.setattr(api, "spin_once", Mock())
    timer = Mock()
    timer.monotonic.side_effect = [0, 5]
    monkeypatch.setitem(env, "time", timer)
    publisher.get_subscription_count.side_effect = [0, 0, 0]
    probe["publish_series"]("/no_listener")
    assert json.loads(capsys.readouterr().out)["messages"] == []
    api.spin_once.assert_not_called()
    timer.monotonic.side_effect = [0, 1]
    publisher.get_subscription_count.side_effect = [0, 1, 1]
    probe["publish_series"]("/test")
    source = json.loads(capsys.readouterr().out)
    published = [entry.args[0].data for entry in publisher.publish.call_args_list]
    assert len(set(published)) == 5 and published == source["messages"]
    assert api.spin_once.call_count == 6
    child = Mock(pid=555, returncode=0)
    source["pid"] = 555
    child.poll.side_effect = [None, 0, 0, 0]
    child.communicate.return_value = (json.dumps(source), None)
    launcher = MagicMock()
    launcher.return_value.__enter__.return_value = child
    monkeypatch.setitem(env, "subprocess", SimpleNamespace(Popen=launcher, PIPE=-1))
    clock = Mock()
    clock.monotonic.side_effect = [0, 1, 2, 2.1, 2.5, 3]
    monkeypatch.setitem(env, "time", clock)

    def subscribe(message, topic, callback, depth):
        """向订阅者回送样本。

        Args:
            message: 消息构造器。
            topic: 随机生成的话题。
            callback: 接收函数。
            depth: 订阅深度。
        """
        assert topic.startswith("/supervisor_flow_") and depth == 10
        for token in published:
            callback(message(data=token))

    node.create_subscription.side_effect = subscribe
    sent, received = probe["observe_series"]()
    assert launcher.call_args.kwargs["text"] is True
    assert api.spin_once.call_count == 8
    assert sent == source and received["messages"] == published
    assert node.destroy_node.call_count == 3
    child.poll.side_effect = [None, None, None]
    clock.monotonic.side_effect = [0, 8, 9]
    with pytest.raises(RuntimeError, match="超时"):
        probe["observe_series"]()
    child.kill.assert_called_once()
    monkeypatch.setitem(env, "observe_series", Mock(return_value=[sent, received]))
    monkeypatch.setitem(
        env, "exchange", Mock(return_value=dict(checks=dict(overlap=False)))
    )
    monkeypatch.setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")
    monkeypatch.delenv("ROS_STATIC_PEERS", raising=False)
    assert probe["main"](tmp_path / "report.json") == 1
    assert node.destroy_node.call_count == 6
