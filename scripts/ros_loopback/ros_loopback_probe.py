"""用两个本机 ROS 2 节点和两个独立回调组验证消息接收及并发调度。"""

import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid


def exchange(sender, receiver, executor, message):
    """向随机话题发一次消息，用双参与方屏障确认两个订阅回调重叠。

    Args:
        sender: 临时发布节点。
        receiver: 临时接收节点。
        executor: 至少有两个线程的执行器。
        message: ROS 字符串消息类型。
    """
    from rclpy.callback_groups import MutuallyExclusiveCallbackGroup

    token = uuid.uuid4().hex
    topic = "/supervisor_probe_" + token
    publisher = sender.create_publisher(message, topic, 1)
    barrier = threading.Barrier(2, timeout=2)
    workers = set()
    lock = threading.Lock()
    done = threading.Event()

    def receive(sample):
        """只计入本轮消息和真正同时运行的回调。

        Args:
            sample: 订阅收到的消息。
        """
        if sample.data != token:
            return
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            done.set()
            return
        with lock:
            workers.add(threading.get_ident())
            if len(workers) == 2:
                done.set()

    for _ in range(2):
        receiver.create_subscription(
            message, topic, receive, 1, callback_group=MutuallyExclusiveCallbackGroup()
        )
    deadline = time.monotonic() + 8
    while publisher.get_subscription_count() < 2 and time.monotonic() < deadline:
        executor.spin_once(timeout_sec=0.05)
    peers = publisher.get_subscription_count()
    if peers >= 2:
        publisher.publish(message(data=token))
        deadline = time.monotonic() + 4
        while not done.is_set() and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.05)
    with lock:
        count = len(workers)
    return dict(
        checks=dict(discovered=peers >= 2, overlap=count == 2),
        metrics=dict(callback_threads=count, subscriptions=peers),
        topic=topic,
    )


def publish_series(topic):
    """独立进程生成并发布新消息，把实际发送的标识回传给父进程。

    Args:
        topic: 此次独占的本机话题。
    """
    import rclpy
    from std_msgs.msg import String

    rclpy.init(args=[])
    node = rclpy.create_node("source_" + str(os.getpid()))
    sent = []
    try:
        pub = node.create_publisher(String, topic, 10)
        deadline = time.monotonic() + 5
        while not pub.get_subscription_count() and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.05)
        if pub.get_subscription_count():
            for _ in range(5):
                token = uuid.uuid4().hex
                pub.publish(String(data=token))
                sent.append(token)
                rclpy.spin_once(node, timeout_sec=0.05)
        print(json.dumps(dict(node="source", pid=os.getpid(), messages=sent)))
    finally:
        node.destroy_node()
        rclpy.shutdown()


def observe_series():
    """在本机接收子进程发布的消息，并记录完整顺序。"""
    import rclpy
    from std_msgs.msg import String

    topic = "/supervisor_flow_" + uuid.uuid4().hex
    node = rclpy.create_node("sink_" + str(os.getpid()))
    received = []

    def receive(sample):
        """按回调到达顺序记录标识。

        Args:
            sample: ROS 字符串消息。
        """
        received.append(sample.data)

    try:
        node.create_subscription(String, topic, receive, 10)
        with subprocess.Popen(
            [sys.executable, __file__, "--publish", topic],
            stdout=subprocess.PIPE,
            text=True,
        ) as child:
            try:
                deadline = time.monotonic() + 8
                while child.poll() is None and time.monotonic() < deadline:
                    rclpy.spin_once(node, timeout_sec=0.05)
                if child.poll() is None:
                    raise RuntimeError("跨进程发布超时")
                output, _ = child.communicate()
                if child.returncode:
                    raise RuntimeError("发布进程执行失败")
                source = json.loads(output)
                if source["pid"] != child.pid:
                    raise RuntimeError("发布进程身份不一致")
                deadline = time.monotonic() + 0.5
                while time.monotonic() < deadline:
                    rclpy.spin_once(node, timeout_sec=0.05)
            finally:
                if child.poll() is None:
                    child.kill()
        return [source, dict(node="sink", pid=os.getpid(), messages=received)]
    finally:
        node.destroy_node()


def main(report):
    """仅发现本机节点，结束后释放执行器和节点，再写验收报告。

    Args:
        report: 本轮新建的 JSON 文件路径。
    """
    os.environ["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"
    os.environ.pop("ROS_STATIC_PEERS", None)
    import rclpy
    from rclpy.executors import MultiThreadedExecutor
    from std_msgs.msg import String

    rclpy.init(args=[])
    executor = MultiThreadedExecutor(num_threads=2)
    nodes = []
    try:
        for name in ("sender", "receiver"):
            node = rclpy.create_node(f"supervisor_{name}_{os.getpid()}")
            nodes.append(node)
            executor.add_node(node)
        data = exchange(*nodes, executor, String)
        data["ros_flows"] = dict(loopback=observe_series())
    finally:
        executor.shutdown()
        for node in nodes:
            node.destroy_node()
        rclpy.shutdown()
    with report.open("x", encoding="utf-8") as stream:
        json.dump(data, stream)
    return int(not all(data["checks"].values()))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--publish":
        os.environ["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"
        os.environ.pop("ROS_STATIC_PEERS", None)
        publish_series(sys.argv[2])
    else:
        raise SystemExit(main(Path(sys.argv[1])))
