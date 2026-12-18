"""验证接口基线及生命周期轨迹。"""

import pytest
from code_supervisor.adapters import validate_settings
from code_supervisor.acceptance import ros_issues
from code_supervisor.ros import ros_packages
from code_supervisor.tasks import CheckError


def test_baseline(tmp_path):
    """检查字段顺序、字面量、改名和空基线。

    Args:
        tmp_path: 隔离的包目录。
    """
    pkg = tmp_path / "src"
    (pkg / "msg").mkdir(parents=True)
    (pkg / "package.xml").write_text(
        "<package><name>demo</name><depend>ament_cmake</depend></package>"
    )
    build = pkg / "CMakeLists.txt"
    build.write_text('project(demo)\nrosidl_generate_interfaces(demo "msg/F.msg")')
    msg = pkg / "msg/F.msg"
    msg.write_text('string key "a#b" # note\nint32 data')
    ros_packages(tmp_path, {}, {}, tmp_path)
    baseline = tmp_path / "base.json"
    (tmp_path / "interface-snapshot.json").rename(baseline)
    options = {"interface_baseline": "base.json"}
    for value, status in [
        ('string key "a#b"\nint32 data', "pass"),
        ('string key "a#c"\nint32 data', "fail"),
        ('int32 data\nstring key "a#b"', "fail"),
    ]:
        msg.write_text(value)
        assert ros_packages(tmp_path, {}, options, tmp_path)["status"] == status
    msg.rename(pkg / "msg/G.msg")
    build.write_text(build.read_text().replace("F.msg", "G.msg"))
    assert ros_packages(tmp_path, {}, options, tmp_path)["status"] == "fail"
    baseline.write_text("{}")
    with pytest.raises(CheckError):
        ros_packages(tmp_path, {}, options, tmp_path)


def test_managed_states():
    """验证受管节点的首状态、转换和终止条件。"""
    options = {"ros_managed_nodes": ["demo"]}
    validate_settings({"acceptance": options})
    with pytest.raises(ValueError):
        validate_settings({"stability": {"ros_managed_nodes": ["demo", "demo"]}})
    with pytest.raises(CheckError):
        list(ros_issues({}, options))
    for states, invalid in [
        ("unconfigured inactive active inactive finalized", False),
        ("unconfigured active", True),
        ("unconfigured finalized inactive", True),
        ("inactive active", True),
    ]:
        assert (
            bool(list(ros_issues({"ros_states": {"demo": states.split()}}, options)))
            == invalid
        )


def test_nested_parameters(tmp_path):
    """核对跨层类型和必须显式提供的参数，默认值不能替代项目要求。

    Args:
        tmp_path: 独立项目目录。
    """
    from code_supervisor.ros import ros_parameters

    (tmp_path / "a.py").write_text(
        "node.declare_parameter('link.port',42)\nnode.declare_parameter('mode',1)"
    )
    config = tmp_path / "a.yaml"
    config.write_text("demo:\n  ros__parameters:\n    link:\n      port: true\n")
    options = dict(
        source="a.py",
        config="a.yaml",
        node="demo",
        required_parameters=["link.port", "mode"],
    )
    validate_settings({"ros2-parameters": options})
    row = ros_parameters(tmp_path, {"a.py": "python"}, options, tmp_path)
    assert {issue["rule"] for issue in row["findings"]} == {
        "ROS-TYPE",
        "ROS-MISSING-PARAMETER",
    }
    config.write_text(
        "demo:\n  ros__parameters:\n    link:\n      port: 42\n    mode: 1\n"
    )
    assert (
        ros_parameters(tmp_path, {"a.py": "python"}, options, tmp_path)["status"]
        == "pass"
    )
    with pytest.raises(ValueError):
        validate_settings(
            {"ros2-parameters": dict(options, required_parameters=["a", "a"])}
        )


def test_conflicting_parameters():
    """展开不能静默覆盖同名路径或无限递归。"""
    from code_supervisor.ros import parameter_map

    assert parameter_map({"link": {"port": 1}}) == {"link.port": 1}
    loop = {}
    loop["link"] = loop
    for value in (
        loop,
        {"link": {"port": 1}, "link.port": 2},
        {"link": {}},
        {"a..b": 1},
    ):
        with pytest.raises(CheckError):
            parameter_map(value)


def test_wrapped_default(tmp_path):
    """明确构造的字符串可核对类型，运行期表达式仍需复核。

    Args:
        tmp_path: 临时 C++ 源码目录。
    """
    from code_supervisor.ros import declarations

    path = tmp_path / "a.cpp"
    path.write_text(
        'void f(){ setting("a",std::string("active")); setting("b",std::string(get())); }'
    )
    assert list(declarations(path, "setting", {})) == [
        (1, "a", "active"),
        (1, "b", None),
    ]


def test_ros_scalar_types(tmp_path):
    """分开处理默认值、局部变量类型、模板类型和无法解析的表达式。

    Args:
        tmp_path: 临时节点目录。
    """
    import json
    from code_supervisor.ros import ros_parameters

    (tmp_path / "n.cpp").write_text("""
void start() {
  const int port = read();
  auto a = setting("a", port);
  auto b = setting<bool>("b", flag());
  { const bool port = true; auto c = setting("c", port); }
  auto d = setting("d", unknown());
  auto e = setting("e", 2);
}
""")
    (tmp_path / "n.yaml").write_text(
        "n:\n  ros__parameters: {a: 42, b: true, c: 1, d: 2, e: 4}"
    )
    row = ros_parameters(
        tmp_path,
        {"n.cpp": "cpp"},
        dict(source="n.cpp", config="n.yaml", node="n", function="setting"),
        tmp_path,
    )
    assert [item["rule"] for item in row["findings"]] == ["ROS-TYPE"]
    assert [item["reason"] for item in row["exceptions"]] == ["d 类型需人工确认"]
    evidence = json.loads((tmp_path / "parameters.json").read_text())
    assert evidence["inferred_types"] == {"a": "int", "b": "bool", "c": "bool"}
    assert evidence["overridden_defaults"] == ["e"]


def test_unknown_parameter_templates(tmp_path):
    """容器及未知类型不能退回到默认实参的标量类型。

    Args:
        tmp_path: 临时节点目录。
    """
    from code_supervisor.ros import declarations

    path = tmp_path / "n.cpp"
    path.write_text(
        'void f(){ int port=1; setting<std::vector<int>>("a", port); setting<Alias>("b", 1); }'
    )
    assert list(declarations(path, "setting", {})) == [(1, "a", None), (1, "b", None)]
