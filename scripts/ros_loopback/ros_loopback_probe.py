"""用两个本机 ROS 2 节点和两个独立回调组验证消息接收及并发调度。"""

import json
import os
from pathlib import Path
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
    finally:
        executor.shutdown()
        for node in nodes:
            node.destroy_node()
        rclpy.shutdown()
    with report.open("x", encoding="utf-8") as stream:
        json.dump(data, stream)
    return int(not all(data["checks"].values()))


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
