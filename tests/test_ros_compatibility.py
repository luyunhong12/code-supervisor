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
