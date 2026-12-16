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


def group_members(leader):
    """枚举本轮独立进程组中的存活成员。

    Args:
        leader: 进程组长的编号。
    """
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        pid = int(path.name)
        try:
            if os.getpgid(pid) != leader:
                continue
            fields = (path / "stat").read_bytes().rsplit(b") ", 1)[1].split()
            if fields[0] not in {b"Z", b"X"} and int(fields[2]) == leader:
                yield pid, int(fields[19])
        except ProcessLookupError:
            continue
        except FileNotFoundError:
            continue


def member_exited(leader, pid, birth):
    """允许子进程释放内存映射后短暂保留进程表项，仅确认原身份离组才忽略。

    Args:
        leader: 受监测进程组编号。
        pid: 读取失败的子进程。
        birth: 首次枚举时的启动时钟值。
    """
    for delay in (0, 0.002, 0.008, 0.02):
        if delay:
            time.sleep(delay)
        if (pid, birth) not in group_members(leader):
            return True
    return False


def group_sample(leader, previous):
    """聚合同一进程组内的资源，按进程身份累计非负 CPU 增量。

    Args:
        leader: 本轮命令的进程组编号。
        previous: 上一周期成员的累计 CPU 秒数。
    """
    current = {}
    totals = dict(rss_mib=0.0, threads=0, open_fds=0)
    members = []
    delta = 0.0
    for pid, birth in group_members(leader):
        try:
            cpu, values = read_sample(pid)
        except (FileNotFoundError, ProcessLookupError, KeyError) as exc:
            if pid == leader:
                raise
            if not member_exited(leader, pid, birth):
                raise CheckError(f"子进程 {pid} 资源采集失败：{exc}") from exc
            continue
        key = (pid, birth)
        current[key] = cpu
        change = max(0, cpu - previous.get(key, 0))
        delta += change
        members.append(dict(pid=pid, start_ticks=birth, cpu_seconds=change, **values))
        for metric, value in values.items():
            totals[metric] += value
    if not any(pid == leader for pid, _ in current):
        raise ProcessLookupError("未获取主进程采样")
    totals["processes"] = len(current)
    return current, delta, totals, members


class Monitor:
    """按固定间隔采样，逐条落盘并保留峰值。"""

    def __init__(self, output, interval, group=False):
        """设置本轮独立的采样路径和间隔。

        Args:
            output: 证据目录。
            interval: 采样周期秒数。
            group: 是否汇总同组子进程。
        """
        self.path = output / "resources.jsonl"
        self.interval = interval
        self.group = group
        self.count = 0
        self.duration = 0.0
        self.max_gap_ms = 0.0
        self.peaks = {}

    def wait(self, proc, timeout):
        """主进程结束后核对同组残留，异常由命令执行器统一清理。

        Args:
            proc: 由执行器新建的进程组长。
            timeout: 运行时限。
        """
        code = self.collect(proc, timeout)
        if self.group and any(group_members(proc.pid)):
            raise CheckError("主进程退出后同组仍有活动进程，要求命令负责等待子进程")
        return code

    def collect(self, proc, timeout):
        """监测到主进程退出，累计等待受原命令超时约束。

        Args:
            proc: 当前检查新启动的子进程。
            timeout: 最大运行秒数。
        """
        start = previous = time.monotonic()
        last_cpu = 0.0
        prior = {}
        members = []
        with self.path.open("x", encoding="utf-8") as stream:
            while True:
                remaining = timeout - (time.monotonic() - start)
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(proc.args, timeout)
                try:
                    result = proc.wait(timeout=min(self.interval, remaining))
                    self.max_gap_ms = max(
                        self.max_gap_ms, (time.monotonic() - previous) * 1000
                    )
                    return result
                except subprocess.TimeoutExpired:
                    if remaining <= self.interval:
                        raise subprocess.TimeoutExpired(proc.args, timeout) from None
                try:
                    if self.group:
                        prior, delta, values, members = group_sample(proc.pid, prior)
                        cpu = last_cpu + delta
                    else:
                        cpu, values = read_sample(proc.pid)
                except (OSError, ValueError, IndexError, KeyError) as exc:
                    # Linux 退出时可能先释放内存映射，再允许父进程回收。
                    grace = min(0.05, max(0, timeout - (time.monotonic() - start)))
                    try:
                        result = proc.wait(timeout=grace)
                        self.max_gap_ms = max(
                            self.max_gap_ms, (time.monotonic() - previous) * 1000
                        )
                        return result
                    except subprocess.TimeoutExpired:
                        raise CheckError(f"进程资源采集失败：{exc}") from exc
                now = time.monotonic()
                self.max_gap_ms = max(self.max_gap_ms, (now - previous) * 1000)
                values["cpu_percent"] = 100 * (cpu - last_cpu) / (now - previous)
                previous, last_cpu = now, cpu
                self.duration = now - start
                self.count += 1
                for key, value in values.items():
                    self.peaks[key] = max(value, self.peaks.get(key, value))
                record = dict(seconds=self.duration, **values)
                if self.group:
                    record["members"] = members
                print(
                    json.dumps(record),
                    file=stream,
                    flush=True,
                )


def thread_span(path, minimum):
    """返回连续观测到指定线程数的最长采样跨度，不能证明实际并行执行。

    Args:
        path: 主进程逐次采样记录。
        minimum: 同时存在的最少线程数。
    """
    start = None
    longest = 0.0
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row["threads"] < minimum:
                start = None
            elif start is None:
                start = row["seconds"]
            else:
                longest = max(longest, row["seconds"] - start)
    return longest


def growth_summary(path, limits, window):
    """按连续三个完整窗口的中位数统计最大持续增量。

    Args:
        path: 本轮逐次采样记录。
        limits: 需要核对的资源名称和上限。
        window: 每个窗口的采样数。
    """
    history = deque(maxlen=3)
    batch = []
    tail = deque(maxlen=window)
    summary = {key: dict(increase=0, medians=[], end_sample=None) for key in limits}
    with path.open(encoding="utf-8") as stream:
        for index, line in enumerate(stream, 1):
            batch.append(json.loads(line))
            tail.append(batch[-1])
            if len(batch) < window:
                continue
            history.append({key: median(row[key] for row in batch) for key in limits})
            if index == window:
                for key in limits:
                    summary[key]["initial"] = history[-1][key]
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
    for key, detail in summary.items():
        if "initial" in detail:
            detail["final"] = median(row[key] for row in tail)
            detail["drift"] = detail["final"] - detail["initial"]
    return summary


def monitor(root, files, options, output):
    """在新副本中测量命令的资源峰值，短跑或缺少采样不能通过。

    Args:
        root: 目标工程根目录。
        files: 项目扫描清单。
        options: 命令、快照输入、采样周期、最短时长及峰值上限。
        output: 本轮证据目录。
    """
    if not Path("/proc/self/stat").is_file():
        raise CheckError("资源采样需要 Linux procfs")
    work = snapshot(root, output, options)
    replacements = {"{workspace}": str(work)}
    report = None
    if "recovery_report" in options:
        report = work / options["recovery_report"]
        if report.exists() or report.resolve() != report.absolute():
            raise CheckError("恢复报告必须由本轮命令在副本内新建")
        replacements["{report}"] = str(report)
    command = argv(options, "argv", replacements)
    group = options.get("process_group", False)
    tracker = Monitor(output, options.get("interval_ms", 500) / 1000, group)
    result = execute(
        command,
        work,
        output / "monitor.log",
        options.get("timeout", 300),
        finding_codes=(),
        monitor=tracker,
    )
    result.update(
        process_group=group,
        samples=tracker.count,
        peaks=tracker.peaks,
        evidence=str(tracker.path),
        sampled_seconds=tracker.duration,
        max_sample_gap_ms=tracker.max_gap_ms,
        scope=(
            "本轮进程组采样总量，RSS 可能重复计算共享页，CPU 以单核为 100%，不含已脱组或采样间隙内结束的进程"
            if group
            else "仅测量本轮主进程的采样峰值，CPU 百分比以单核为 100%，不含子进程和采样间隙的瞬时尖峰"
        ),
    )
    if result["status"] != "pass":
        result.setdefault("reason", f"命令退出码 {result.get('returncode')}")
        return result
    if (
        "max_sample_gap_ms" in options
        and tracker.max_gap_ms > options["max_sample_gap_ms"]
    ):
        return dict(
            result,
            status="error",
            reason=f"最大采样间隔 {tracker.max_gap_ms:.2f} 毫秒超过限制，观测不完整",
        )
    if tracker.count < 2 or tracker.duration < options["min_seconds"]:
        return dict(result, status="error", reason="采样不足两次或未达到最短观测时长")
    if group and tracker.peaks["processes"] < options.get("min_processes", 1):
        return dict(result, status="error", reason="采样未达到指定并发进程数量")
    if "min_threads" in options:
        result["thread_span_seconds"] = thread_span(
            tracker.path, options["min_threads"]
        )
        if result["thread_span_seconds"] < options["min_thread_seconds"]:
            return dict(result, status="error", reason="未观测到足够长的连续多线程负载")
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
    drift = options.get("drift_limits")
    if growth or drift:
        window = options.get("window_samples", 5)
        if tracker.count < 3 * window:
            return dict(
                result,
                status="error",
                findings=issues,
                reason="增长检查不足三个完整采样窗口",
            )
        result["growth"] = growth_summary(
            tracker.path, (growth or {}) | (drift or {}), window
        )
        for key, limit in (drift or {}).items():
            change = result["growth"][key]["drift"]
            if change > limit:
                issues.append(
                    finding(
                        "",
                        1,
                        "RESOURCE-DRIFT",
                        f"{key} 首尾窗口中位数增加 {change:.3f} 超过 {limit}，请核对负载和资源释放",
                    )
                )
        for key, limit in (growth or {}).items():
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
    if report is not None:
        from .acceptance import recovery_times
        from .runtime_contracts import read_json

        if not report.is_file() or report.resolve() != report.absolute():
            raise CheckError("缺少本轮恢复报告或路径包含链接")
        data = read_json(report)
        if not isinstance(data, dict):
            raise CheckError("恢复报告必须为 JSON 对象")
        result["recovery_ms"] = recovery_times(
            data, options["recovery_ms"], issues, options.get("min_recoveries")
        )
        result["recovery_report"] = str(report)
    return dict(result, status="fail" if issues else "pass", findings=issues)
