"""在 Linux 上采集隔离命令主进程的资源使用证据。"""

from collections import deque
import json
from statistics import median
import os
from pathlib import Path
import subprocess
import time

from .checks import finding
from .process import execute
from .tasks import CheckError, argv, snapshot

METRICS = {"rss_mib", "cpu_percent", "threads", "open_fds"}


def read_sample(pid):
    """仅采集目标进程计数，不记录文件描述符指向的内容。

    Args:
        pid: 本次命令的主进程编号。
    """
    folder = Path("/proc") / str(pid)
    fields = (folder / "stat").read_bytes().rsplit(b") ", 1)[1].split()
    # 去除 pid 和包含空格或右括号的 comm 后，索引 0 为 stat 第 3 列。
    cpu = (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    status = dict(
        line.split(":", 1)
        for line in (folder / "status").read_text(errors="replace").splitlines()
        if ":" in line
    )
    rss = float(status["VmRSS"].split()[0]) / 1024
    return cpu, dict(
        rss_mib=rss,
        threads=int(status["Threads"]),
        open_fds=sum(1 for _ in (folder / "fd").iterdir()),
    )


class Monitor:
    """按固定间隔采样，逐条落盘并保留峰值。"""

    def __init__(self, output, interval):
        """设置本轮独立的采样路径和间隔。

        Args:
            output: 证据目录。
            interval: 采样周期秒数。
        """
        self.path = output / "resources.jsonl"
        self.interval = interval
        self.count = 0
        self.duration = 0.0
        self.peaks = {}

    def wait(self, proc, timeout):
        """监测到主进程退出，累计等待受原命令超时约束。

        Args:
            proc: 当前检查新启动的子进程。
            timeout: 最大运行秒数。
        """
        start = previous = time.monotonic()
        last_cpu = 0.0
        with self.path.open("x", encoding="utf-8") as stream:
            while True:
                remaining = timeout - (time.monotonic() - start)
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(proc.args, timeout)
                try:
                    return proc.wait(timeout=min(self.interval, remaining))
                except subprocess.TimeoutExpired:
                    if remaining <= self.interval:
                        raise subprocess.TimeoutExpired(proc.args, timeout) from None
                try:
                    cpu, values = read_sample(proc.pid)
                except (OSError, ValueError, IndexError, KeyError) as exc:
                    # Linux 退出时可能先释放内存映射，再允许父进程回收。
                    grace = min(0.05, max(0, timeout - (time.monotonic() - start)))
                    try:
                        return proc.wait(timeout=grace)
                    except subprocess.TimeoutExpired:
                        raise CheckError(f"进程资源采集失败：{exc}") from exc
                now = time.monotonic()
                values["cpu_percent"] = 100 * (cpu - last_cpu) / (now - previous)
                previous, last_cpu = now, cpu
                self.duration = now - start
                self.count += 1
                for key, value in values.items():
                    self.peaks[key] = max(value, self.peaks.get(key, value))
                print(
                    json.dumps(dict(seconds=self.duration, **values)),
                    file=stream,
                    flush=True,
                )


def growth_summary(path, limits, window):
    """按连续三个完整窗口的中位数统计最大持续增量。

    Args:
        path: 本轮逐次采样记录。
        limits: 需要核对的资源名称和上限。
        window: 每个窗口的采样数。
    """
    history = deque(maxlen=3)
    batch = []
    summary = {key: dict(increase=0, medians=[], end_sample=None) for key in limits}
    with path.open(encoding="utf-8") as stream:
        for index, line in enumerate(stream, 1):
            batch.append(json.loads(line))
            if len(batch) < window:
                continue
            history.append({key: median(row[key] for row in batch) for key in limits})
            batch.clear()
            if len(history) < 3:
                continue
            for key, detail in summary.items():
                first, middle, last = (row[key] for row in history)
                if first < middle < last and last - first > detail["increase"]:
                    detail.update(
                        increase=last - first,
                        medians=[first, middle, last],
                        end_sample=index,
                    )
    return summary


def monitor(root, files, options, output):
    """在新副本中测量单进程的资源峰值，短跑或缺少采样不能通过。

    Args:
        root: 目标工程根目录。
        files: 项目扫描清单。
        options: 命令、快照输入、采样周期、最短时长及峰值上限。
        output: 本轮证据目录。
    """
    if not Path("/proc/self/stat").is_file():
        raise CheckError("资源采样需要 Linux procfs")
    work = snapshot(root, output, options)
    command = argv(options, "argv", {"{workspace}": str(work)})
    tracker = Monitor(output, options.get("interval_ms", 500) / 1000)
    result = execute(
        command,
        work,
        output / "monitor.log",
        options.get("timeout", 300),
        finding_codes=(),
        monitor=tracker,
    )
    result.update(
        samples=tracker.count,
        peaks=tracker.peaks,
        evidence=str(tracker.path),
        sampled_seconds=tracker.duration,
        scope="仅测量本轮主进程的采样峰值，CPU 百分比以单核为 100%，不含子进程和采样间隙的瞬时尖峰",
    )
    if result["status"] != "pass":
        result.setdefault("reason", f"命令退出码 {result.get('returncode')}")
        return result
    if tracker.count < 2 or tracker.duration < options["min_seconds"]:
        return dict(result, status="error", reason="采样不足两次或未达到最短观测时长")
    issues = []
    for key, limit in options["limits"].items():
        value = tracker.peaks[key]
        if value > limit:
            issues.append(
                finding(
                    "", 1, "RESOURCE-LIMIT", f"{key} 峰值 {value:.3f} 超过上限 {limit}"
                )
            )
    growth = options.get("growth_limits")
    if growth:
        window = options.get("window_samples", 5)
        if tracker.count < 3 * window:
            return dict(
                result,
                status="error",
                findings=issues,
                reason="增长检查不足三个完整采样窗口",
            )
        result["growth"] = growth_summary(tracker.path, growth, window)
        for key, limit in growth.items():
            increase = result["growth"][key]["increase"]
            if increase > limit:
                issues.append(
                    finding(
                        "",
                        1,
                        "RESOURCE-GROWTH",
                        f"{key} 连续三个窗口中位数上升，增量 {increase:.3f} 超过 {limit}，请排查资源未释放",
                    )
                )
    return dict(result, status="fail" if issues else "pass", findings=issues)
