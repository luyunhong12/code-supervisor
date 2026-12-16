"""Linux 用户服务中的定时回归、常驻检查探针与资源采样。"""

from collections import Counter, deque
from statistics import median
from math import ceil
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback

from code_supervisor import cli
from code_supervisor.resources import read_sample

GIB = 1024**3
STOP = False
PERIOD = 1800
DAY = 86400
CLI = [sys.executable, "-m", "code_supervisor.cli"]


def stop(signum, frame):
    """让主循环保存中断结论。

    Args:
        signum: 收到的系统信号。
        frame: 被中断的调用栈。
    """
    global STOP
    STOP = True


def stamp():
    """返回包含时区的 UTC 时间。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save(path, text):
    """原子更新可随时读取的汇总。

    Args:
        path: 文件路径。
        text: 最新文本。
    """
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def append(path, row):
    """及时落盘，保留中断前的历史。

    Args:
        path: 追加日志路径。
        row: 一条证据。
    """
    with path.open("a", encoding="utf-8") as stream:
        print(json.dumps(dict(at=stamp(), **row), ensure_ascii=False), file=stream)


def usage():
    """使用服务专属 cgroup v2 统计所有工具，包括独立会话子进程。"""
    group = Path("/sys/fs/cgroup") / Path(
        "/proc/self/cgroup"
    ).read_text().strip().split("::")[-1].lstrip("/")
    if group.name != "code-supervisor-endurance.service":
        raise RuntimeError("请通过 scripts/endurance.sh 启动独立服务")
    pids = (group / "cgroup.procs").read_text().split()
    fds = 0
    for pid in pids:
        try:
            fds += len(list((Path("/proc") / pid / "fd").iterdir()))
        except (FileNotFoundError, ProcessLookupError):
            continue
    stats = dict(line.split() for line in (group / "cpu.stat").read_text().splitlines())
    return dict(
        cpu_s=int(stats["usage_usec"]) / 1e6,
        memory_mib=round(int((group / "memory.current").read_text()) / 2**20, 2),
        processes=len(pids),
        threads=int((group / "pids.current").read_text()),
        fds=fds,
    )


def probe(work):
    """同一 Python 进程反复检查正常、错误、未执行、恢复四种输入。

    Args:
        work: 本次探针专用目录。
    """
    project = work / "probe"
    project.mkdir()
    config = project / "supervisor.toml"
    source = project / "app.py"
    results = []
    for index, (code, expected) in enumerate(
        [("pass", 0), ("try: pass\nexcept: pass", 1), ("pass", 2), ("pass", 0)]
    ):
        source.write_text(code + "\n")
        config.write_text(
            'version=1\nchecks=["python-cleanup"]\n'
            + ('[required]\nfull=["missing-test"]\n' if expected == 2 else "")
        )
        out = work / str(index)
        original = sys.argv
        try:
            sys.argv = [
                "supervisor",
                "check",
                str(project),
                "--profile",
                "full",
                "--output",
                str(out),
            ]
            with (
                (work / "probe.log").open("a") as log,
                redirect_stdout(log),
                redirect_stderr(log),
            ):
                rc = cli.main()
        finally:
            sys.argv = original
        data = json.loads(next(out.glob("*/report.json")).read_text())
        if (
            rc != expected
            or data["exit_code"] != expected
            or not data["source_unchanged"]
        ):
            raise RuntimeError(f"探针预期 {expected} 实际 {rc}")
        if expected == 1 and not any(
            f["rule"] == "PY-SILENT-EXCEPT"
            for row in data["results"]
            for f in row.get("findings", [])
        ):
            raise RuntimeError("未检出空异常处理")
        if expected == 2 and not any(
            row["id"] == "missing-test" and row["status"] == "not-run"
            for row in data["results"]
        ):
            raise RuntimeError("缺少必需检查未执行证据")
        results.append(rc)
    return results


def schedule(number):
    """构造半小时一个周期的任务清单。

    Args:
        number: 从零开始的周期序号。
    """
    yield "doctor", [*CLI, "doctor", "--language", "all", "--verify"]
    yield "exit-recovery", []
    yield "stock-demo", []
    yield "gradle-error", []
    yield "gradle-fixed", []
    if number % 2 == 0:
        yield "self", []
        yield "mypy", [
            sys.executable,
            "-m",
            "mypy",
            "src/code_supervisor",
            "--ignore-missing-imports",
            "--cache-dir",
            os.devnull,
        ]
        for name in ("java-demo", "spring-demo", "twin-demo"):
            yield name, []
    if number % 4 == 0:
        yield "ros-loopback", []
        if os.environ.get("ENDURANCE_TSAN") == "1":
            yield "tsan", [sys.executable, "scripts/verify_tsan.py", "--rounds", "1"]
        for name in (
            "python-demo",
            "cpp-demo",
            "contracts-demo",
            "contracts-demo-static",
            "frontend-demo",
            "frontend-demo-static",
        ):
            yield name, []
    if number % 12 == 0:
        yield "release", ["bash", "scripts/verify-release.sh"]


def command(name, argv, work):
    """为构建准备独立副本，项目源码和工具依赖来自启动快照。

    Args:
        name: 任务名称。
        argv: 自定义命令或空列表。
        work: 本轮临时目录。
    """
    if name == "release":
        return [*argv, str(work / "dist")]
    if argv:
        return argv
    project = work / "project"
    options = ["--run-commands", "--output", str(work / "reports")]
    if name == "exit-recovery":
        project.mkdir()
        (project / "app.py").write_text("pass\n")
        (project / "supervisor.toml").write_text(
            'version=1\nchecks=["python-cleanup"]\n[[commands]]\nid="broken-job"\nargv=["{python}","-c","import os; os._exit(17)"]\n[[commands]]\nid="next-job"\nargv=["{python}","-c","print(42)"]\n'
        )
        return [*CLI, "check", str(project), "--profile", "full", *options]
    if name == "ros-loopback":
        return [
            "bash",
            "-ec",
            'source /opt/ros/jazzy/setup.bash && exec "$@"',
            "ros",
            *CLI,
            "check",
            "scripts/ros_loopback",
            "--profile",
            "full",
            "--strict-scope",
            *options,
        ]
    if name == "self":
        project = Path.cwd()
    elif name.startswith("gradle-"):
        folder = project / "src/main/java"
        folder.mkdir(parents=True)
        value = '"wrong"' if name == "gradle-error" else "42"
        (folder / "Demo.java").write_text(
            "class Demo { int count() { return " + value + "; } }"
        )
        (project / "build.gradle").write_text("plugins { id 'java' }\n")
        options.extend(["--auto", "--strict-scope"])
    else:
        demo = name.removesuffix("-static")
        source = Path.cwd() / "examples" / demo
        shutil.copytree(
            source,
            project,
            symlinks=True,
            ignore=shutil.ignore_patterns(
                ".generated", "node_modules", "target", "build"
            ),
        )
        if demo in {"frontend-demo", "contracts-demo", "twin-demo"}:
            deps = Path.cwd() if demo == "contracts-demo" else source
            (project / "node_modules").symlink_to(deps / "node_modules")
        if name.endswith("-static"):
            options.extend(["--config", str(source.parent / "frontend-static.toml")])
        if name not in {"frontend-demo", "contracts-demo"}:
            options.append("--strict-scope")
    profile = (
        "full"
        if name in {"self", "spring-demo"} or name.endswith("-static")
        else "deep"
    )
    return [*CLI, "check", str(project), "--profile", profile, *options]


def evidence(name, work, code):
    """检查进程状态与本轮结构化结果，负例必须确实触发编译失败。

    Args:
        name: 任务名称。
        work: 当前任务临时目录。
        code: 命令退出码。
    """
    if name == "doctor":
        tools = json.loads((work / "run.log").read_text())
        return code == 0 and bool(tools) and all(
            row["available"] for row in tools
        ), dict(tools=[r["tool"] for r in tools])
    if name in {"mypy", "tsan", "release"}:
        return code == 0, dict(exit_code=code)
    (report,) = (work / "reports").glob("*/report.json")
    data = json.loads(report.read_text())
    statuses = {
        item["id"]: item["status"]
        for item in data["results"]
        if item.get("selected", True)
    }
    ok = (
        bool(statuses)
        and data["exit_code"] == code
        and data["source_unchanged"] is True
    )
    if name == "exit-recovery":
        ok = (
            ok
            and code == 2
            and statuses
            == {"python-cleanup": "pass", "broken-job": "error", "next-job": "pass"}
            and any(
                row["id"] == "broken-job" and row.get("returncode") == 17
                for row in data["results"]
            )
        )
    elif name == "gradle-error":
        content = (report.parent / "gradle-build.log").read_text(errors="replace")
        ok = (
            ok
            and code == 2
            and statuses == {"gradle-build": "error", "java-static": "pass"}
            and "compileJava FAILED" in content
            and "String" in content
            and "int" in content
        )
    else:
        ok = ok and code == 0 and all(s == "pass" for s in statuses.values())
    if name == "gradle-fixed":
        ok = ok and (work / "project/build/classes/java/main/Demo.class").is_file()
    if name == "self":
        ok = ok and any(
            item["id"] == "tests" and item.get("tests", 0) > 0
            for item in data["results"]
        )
    if not all(
        (report.parent / file).stat().st_size
        for file in ("report.html", "report.txt", "report.sarif")
    ):
        ok = False
    return ok, dict(
        checks=statuses,
        tests=sum(
            row.get("tests", 0)
            for row in data["results"]
            if isinstance(row.get("tests"), int)
        ),
        inputs=hashlib.sha256(
            json.dumps(data["hashes"], sort_keys=True).encode()
        ).hexdigest(),
    )


class Session:
    """保存单次运行的时钟、资源峰值和每个任务的累计结果。"""

    def __init__(self, root, mode):
        """初始化独立运行目录。

        Args:
            root: 本次输出目录。
            mode: 正式耐久运行或单轮验证。
        """
        self.root = root
        self.start = time.monotonic()
        self.mode = mode
        self.begin = stamp()
        self.end = self.start + (DAY if mode == "start" else 2400)
        self.rounds = 0
        self.counts = Counter()
        self.timings = {}
        self.initial = []
        self.recent = deque(maxlen=60)
        self.drift = {}
        self.warnings = set()
        self.space = None
        self.idle_samples = 0
        self.errors = Counter()
        self.baselines = {}
        self.peaks = {}
        self.last = None
        self.first = None
        self.resident = {}
        self.next_probe = self.next_sample = self.start
        self.revision = (root / "revision").read_text().strip()
        self.suspended = time.clock_gettime(time.CLOCK_BOOTTIME) - self.start

    def summary(self, state, task):
        """写入机器可读数据与中文摘要。

        Args:
            state: 运行状态或最终结论。
            task: 当前阶段。
        """
        info = dict(
            mode=self.mode,
            commit=self.revision,
            started=self.begin,
            updated=stamp(),
            elapsed_s=round(time.monotonic() - self.start, 1),
            state=state,
            task=task,
            rounds=self.rounds,
            runs=self.counts,
            failures=self.errors,
            peaks=self.peaks,
            timing_s={
                name: dict(
                    first=rows[0],
                    latest=rows[-1],
                    p95=sorted(rows)[ceil(len(rows) * 0.95) - 1],
                )
                for name, rows in self.timings.items()
            },
            resident_change=self.drift,
            warnings=sorted(self.warnings),
            tsan=os.environ.get("ENDURANCE_TSAN") == "1",
            resident_first=self.first,
            resident_latest=self.resident,
        )
        save(self.root / "summary.json", json.dumps(info, ensure_ascii=False, indent=2))
        lines = [
            f"# {state} · {self.mode}",
            f"版本 {self.revision}",
            "",
            f"开始 {self.begin} · 更新 {info['updated']}",
            f"已运行 {info['elapsed_s']} 秒，完成 {self.rounds} 轮。当前阶段 {task}。",
            "",
            "| 任务 | 执行次数 | 异常次数 | 首次/最近/P95（秒） |",
            "|---|---:|---:|---|",
        ]
        for name in sorted(self.counts.keys() | self.errors.keys()):
            times = "/".join(str(v) for v in info["timing_s"].get(name, {}).values())
            lines.append(
                f"| {name} | {self.counts[name]} | {self.errors[name]} | {times} |"
            )
        lines.extend(
            [
                "",
                "## 资源采样",
                f"服务峰值 {self.peaks}",
                f"常驻进程首次 {self.first}",
                f"最近 {self.resident}",
                f"首尾窗口中位数变化 {self.drift}",
                "待复核 " + ("、".join(sorted(self.warnings)) or "暂无阈值告警"),
                "TSan 对照 " + ("已加入计划" if info["tsan"] else "未加入计划"),
                "",
                "仅覆盖已执行任务。资源变化需结合 samples.jsonl 和 events.jsonl 复核。",
            ]
        )
        save(self.root / "summary.md", "\n".join(lines) + "\n")

    def record(self, name, start, ok, details):
        """记录结果与耗时，累计异常不会被后续成功覆盖。

        Args:
            name: 任务标识。
            start: 起始单调时钟值。
            ok: 本次判定。
            details: 结构化证据。
        """
        self.timings.setdefault(name, []).append(round(time.monotonic() - start, 3))
        self.counts[name] += 1
        if not ok:
            self.errors[name] += 1
        append(
            self.root / "events.jsonl",
            dict(
                name=name,
                ok=ok,
                elapsed_s=round(time.monotonic() - start, 3),
                details=details,
            ),
        )

    def tick(self, task):
        """检查时限、磁盘余量和资源，用同一解释器周期性调用检查入口。

        Args:
            task: 当前运行的任务名。
        """
        now = time.monotonic()
        if STOP:
            raise InterruptedError("用户中止")
        if time.clock_gettime(time.CLOCK_BOOTTIME) - now - self.suspended > 10:
            raise RuntimeError("检测到系统挂起，连续运行证据中断")
        if now >= self.next_sample:
            if self.last and now - self.last[0] > 30:
                self.warnings.add("资源采样间隔超过 30 秒")
            self.next_sample = now + 5
            free = min(
                shutil.disk_usage(self.root).free,
                shutil.disk_usage(tempfile.gettempdir()).free,
            )
            if free < 5 * GIB:
                raise RuntimeError("磁盘可用空间不足 5 GiB")
            if self.space is None:
                self.space = free
            if self.space - free > 5 * GIB:
                self.warnings.add("所在分区可用空间下降超过 5 GiB")
            row = usage()
            if task in {"等待下一轮", "持续采样"} and row["processes"] > 1:
                self.idle_samples += 1
                if self.idle_samples >= 6:
                    self.warnings.add("空闲期连续六次采样仍有子进程")
            else:
                self.idle_samples = 0
            cpu = row.pop("cpu_s")
            if self.last:
                row["cpu_percent"] = round(
                    100 * (cpu - self.last[1]) / (now - self.last[0]), 2
                )
            self.last = (now, cpu)
            for key, value in row.items():
                self.peaks[key] = max(value, self.peaks.get(key, 0))
            _, self.resident = read_sample(os.getpid())
            if len(self.initial) < 60:
                self.initial.append(self.resident)
            else:
                self.recent.append(self.resident)
            if len(self.recent) == 60:
                for key, limit in (("rss_mib", 64), ("threads", 8), ("open_fds", 32)):
                    change = median(r[key] for r in self.recent) - median(
                        r[key] for r in self.initial
                    )
                    self.drift[key] = round(change, 3)
                    if change > limit:
                        self.warnings.add(f"常驻进程 {key} 增长超过 {limit}")
            if self.first is None:
                self.first = self.resident.copy()
            append(
                self.root / "samples.jsonl",
                dict(
                    task=task,
                    service=row,
                    resident=self.resident,
                    free_gib=round(free / GIB, 2),
                ),
            )
            self.summary("运行中", task)
        if now >= self.next_probe:
            self.next_probe = now + 60
            try:
                with tempfile.TemporaryDirectory(dir=self.root) as temp:
                    checks = probe(Path(temp))
                self.record("resident", now, True, checks)
            except Exception:
                self.record("resident", now, False, traceback.format_exc())

    def job(self, name, argv):
        """在临时工作区运行一项任务，保存证据和有界日志。

        Args:
            name: 任务名称。
            argv: 待执行的程序和参数。
        """
        start = time.monotonic()
        # Pyright 会忽略隐藏祖先目录中的输入，示例需在普通临时目录运行。
        with tempfile.TemporaryDirectory(prefix="supervisor-endurance-") as temp:
            work = Path(temp)
            log = work / "run.log"
            ok = False
            try:
                args = command(name, argv, work)
                env = dict(
                    os.environ, PYTHON=str(Path.cwd() / ".tools/release-env/bin/python")
                )
                with log.open("wb") as stream:
                    child = subprocess.Popen(
                        args, stdout=stream, stderr=subprocess.STDOUT, env=env
                    )
                    try:
                        while child.poll() is None:
                            self.tick(name)
                            if (
                                time.monotonic() >= min(self.end, start + 900)
                                or stream.tell() > 64 * 2**20
                            ):
                                raise TimeoutError(f"{name} 达到时限或日志上限")
                            time.sleep(1)
                    finally:
                        if child.poll() is None:
                            child.kill()
                            child.wait()
                ok, details = evidence(name, work, child.returncode)
                if ok and details != self.baselines.setdefault(name, details):
                    ok = False
                    details = dict(changed=details, baseline=self.baselines[name])
            except (InterruptedError, TimeoutError, RuntimeError):
                raise
            except Exception:
                details = dict(error=traceback.format_exc())
            finally:
                if not ok:
                    for report in (work / "reports").glob("*/report.txt"):
                        with report.open("rb") as stream:
                            (
                                self.root / f"{self.rounds:03d}-{name}.report.txt"
                            ).write_bytes(stream.read(262144))
                if log.is_file():
                    with log.open("rb") as stream:
                        stream.seek(max(0, log.stat().st_size - 262144))
                        (self.root / f"{self.rounds:03d}-{name}.log").write_bytes(
                            stream.read()
                        )
            self.record(name, start, ok, details)

    def run(self):
        """按单调时钟调度，正式运行必须完成全部周期。"""
        target = 48 if self.mode == "start" else 1
        try:
            for number in range(target):
                while time.monotonic() < self.start + number * PERIOD:
                    self.tick("等待下一轮")
                    time.sleep(2)
                for name, argv in schedule(number):
                    self.tick(name)
                    self.job(name, argv)
                self.rounds += 1
            if self.mode == "start":
                while time.monotonic() < self.end:
                    self.tick("持续采样")
                    time.sleep(2)
            self.tick("完成")
            if not self.counts["resident"] or self.errors or self.warnings:
                self.summary("发现异常", "结束")
                return 1
            self.summary(
                "本轮任务通过" if self.mode == "smoke" else "24 小时计划任务通过",
                "结束",
            )
            return 0
        except Exception as exc:
            self.errors["interrupted"] += 1
            append(self.root / "events.jsonl", dict(error=traceback.format_exc()))
            self.summary("未完成", str(exc))
            return 2


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    raise SystemExit(Session(Path(sys.argv[1]), sys.argv[2]).run())
