"""ROS 2 跨语言接口、QoS 和 Python 启动文件的静态分析回归测试。"""

import json

import pytest

from code_supervisor.adapters import advanced_checks, validate_settings


def review(root, snippets, name="ros2-graph", **options):
    """写入测试源码并调度单个静态检查器。

    Args:
        root: 示例工程目录。
        snippets: 文件名到源码的映射。
        name: 检查器标识。
        options: 适配器选项。
    """
    files = {}
    for path, text in snippets.items():
        (root / path).write_text(text)
        files[path] = "python" if path.endswith(".py") else "cpp"
    cfg = dict(checks=[name], settings={name: options})
    validate_settings(cfg["settings"])
    return advanced_checks(root, cfg, files, root, "full", False)[0]


@pytest.mark.parametrize(
    "offer,requested,rules",
    [
        ("rclcpp::QoS(1).reliable()", "10", []),
        ("rclcpp::SensorDataQoS()", "10", ["ROS-QOS"]),
        ("rclcpp::QoS(5).best_effort()", "qos_profile_sensor_data", []),
        (
            "rclcpp::QoS(5)",
            "QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)",
            ["ROS-QOS"],
        ),
        ("rclcpp::QoS(5).transient_local()", "qos_profile_sensor_data", []),
        ("rclcpp::QoS(2).best_effort().reliable()", "1", []),
        ("1", "QoSProfile(depth=10,reliability=ReliabilityPolicy.BEST_EFFORT)", []),
    ],
)
def test_topic(tmp_path, offer, requested, rules):
    """核对头文件别名、导入别名与两个方向的策略要求。

    Args:
        tmp_path: 独立目录。
        offer: 发布端配置。
        requested: 订阅端配置。
        rules: 预期问题标识列表。
    """
    row = review(
        tmp_path,
        {
            "publisher.cpp": f'void f(){{n->create_publisher<State>("status", {offer});}}',
            "types.hpp": "using State = demo::msg::State;",
            "reader.py": f'from demo.msg import State as S\nnode.create_subscription(msg_type=S, topic="status", callback=cb, qos_profile={requested})',
        },
        require_peers=True,
    )
    assert row["status"] == ("fail" if rules else "pass")
    assert [item["rule"] for item in row["findings"]] == rules
    assert len(json.loads((tmp_path / "ros2-graph/endpoints.json").read_text())) == 2


@pytest.mark.parametrize("service,status", [("Switch", "pass"), ("Wrong", "fail")])
def test_service(tmp_path, service, status):
    """同类包装函数的实参映射回服务端。

    Args:
        tmp_path: 临时目录。
        service: 客户端使用的接口。
        status: 期望状态。
    """
    row = review(
        tmp_path,
        {
            "node.cpp": 'void run(){create_service<demo::srv::Switch>("demo/switch", callback);}',
            "client.py": f"""from demo.srv import {service}
class Tester:
    def ask(self, kind, target):
        return self.node.create_client(kind,"demo/"+target)
    def run(self):
        self.ask({service},target="switch")
""",
        },
        require_peers=True,
    )
    assert row["status"] == status
    if status == "fail":
        assert row["findings"][0]["rule"] == "ROS-TYPE-MISMATCH"


@pytest.mark.parametrize(
    "text",
    [
        "node.create_publisher(M, topic, 1)",
        "node.create_subscription(M,'ok',cb,profile)",
        "node.create_client(Unknown,'ok')",
        "# node.create_subscription(M, 'ok', cb, 1)",
    ],
)
def test_unknown(tmp_path, text):
    """动态表达式、未知类型和没有实际端点都不可通过。

    Args:
        tmp_path: 临时目录。
        text: 无法核实的调用。
    """
    assert (
        review(tmp_path, {"demo.py": "from demo.msg import M\n" + text})["status"]
        == "error"
    )


@pytest.mark.parametrize("strict", [True, False])
def test_external_peer(tmp_path, strict):
    """外部节点默认提示，项目可要求全部配对。

    Args:
        tmp_path: 临时目录。
        strict: 是否要求配对。
    """
    row = review(
        tmp_path,
        {"node.py": 'from demo.msg import X\nn.create_publisher(X,"x",1)'},
        require_peers=strict,
    )
    assert row["status"] == ("fail" if strict else "pass")
    assert bool(row["exceptions"]) != strict
    with pytest.raises(ValueError):
        validate_settings({"ros2-graph": {"require_peers": "false"}})


@pytest.mark.parametrize(
    "body,status",
    [
        ('[Declare("cpu"), Config("cpu")]', "pass"),
        ('[Config("cpu",default="1")]', "pass"),
        ('[Config("undefined")]', "fail"),
        ('[Declare("cpu"),Declare("cpu")]', "fail"),
        ('[Declare("cpu", choices=["1","2"],default_value="3")]', "fail"),
        ("[Config(dynamic)]", "error"),
    ],
)
def test_launch(tmp_path, body, status):
    """检查启动参数声明与引用，禁止导入执行启动代码。

    Args:
        tmp_path: 示例目录。
        body: 启动表达式。
        status: 期望检查结果。
    """
    snippet = f"""from launch.actions import DeclareLaunchArgument as Declare
from launch.substitutions import LaunchConfiguration as Config
raise RuntimeError("不应执行")
def generate_launch_description():
    return LaunchDescription({body})
"""
    assert (
        review(tmp_path, {"test.launch.py": snippet}, "ros2-launch")["status"] == status
    )


@pytest.mark.parametrize("kind,expected", [("Move", "pass"), ("Stop", "fail")])
def test_action_pair(tmp_path, kind, expected):
    """同名动作需匹配类型并与服务分组隔离。

    Args:
        tmp_path: 示例目录。
        kind: 客户端动作类型。
        expected: 预期结果。
    """
    row = review(
        tmp_path,
        {
            "n.cpp": 'void run(){rclcpp_action::create_server<demo::action::Move>(node,"move",a,b,c);}',
            "c.py": f"from demo.action import {kind} as M\nActionClient(node,M,'move')",
        },
        require_peers=True,
    )
    assert row["status"] == expected, row
    assert row["actions"] == ["move"] and not row["services"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("rclpy.init()\ntry: rclpy.spin(n)\nfinally: rclpy.try_shutdown()", "pass"),
        ("rclpy.spin(n)\nrclpy.shutdown()", "fail"),
        ("def start(): rclpy.spin(n)\ndef stop(): rclpy.shutdown()", "fail"),
        ("rclpy.init()\nrclpy.shutdown()\nrclpy.spin(n)", "fail"),
        ("executor.spin()", "error"),
    ],
)
def test_lifecycle(tmp_path, text, expected):
    """核对入口，同名调用不能跨函数补齐。

    Args:
        tmp_path: 临时目录。
        text: 示例程序。
        expected: 预期状态。
    """
    row = review(tmp_path, {"app.py": text}, "ros2-lifecycle", files=["app.py"])
    assert row["status"] == expected, row


def test_cpp_lifecycle(tmp_path):
    """同一行的生命周期事件使用列号排序。

    Args:
        tmp_path: 临时目录。
    """
    row = review(
        tmp_path,
        {"n.cpp": "int main(){rclcpp::init();rclcpp::spin(node);rclcpp::shutdown();}"},
        "ros2-lifecycle",
    )
    assert row["status"] == "pass", row


@pytest.mark.parametrize(
    "binding,status",
    [("[]", "pass"), ("other()", "error"), ("[]\n  self.data=other()", "error")],
)
def test_list_binding(tmp_path, binding, status):
    """只有紧邻新建列表时才识别列表内建方法。

    Args:
        tmp_path: 示例工程。
        binding: 绑定语句。
        status: 预期状态。
    """
    row = review(
        tmp_path,
        {
            "n.py": f"class N:\n def setup(self):\n  self.data={binding}\n  self.node.create_subscription(T,'t',self.data.append,10)"
        },
        "ros2-callbacks",
    )
    assert row["status"] == status, row
    if status == "pass":
        assert row["exceptions"][0]["rule"] == "ROS-LIST"


def test_action_fields():
    """动作各段允许同名字段，单段重复或残缺声明必须报告。"""
    from code_supervisor.ros import field_issues

    rows = list(
        field_issues(
            "a.action",
            [
                "string<=32 id",
                "---",
                "uint32 id",
                "uint64 id",
                "---",
                "int32[]",
                "pkg/T[<=8] result",
            ],
        )
    )
    assert [row["line"] for row in rows] == [4, 6]
