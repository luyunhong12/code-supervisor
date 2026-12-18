"""耐久测试计划、常驻进程、异常状态和证据核验。"""

from collections import Counter
import json
from pathlib import Path
import runpy

import pytest

DRIVER = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "scripts/endurance.py")
)


def test_schedule(monkeypatch):
    """核对八个示例的实际次数和可选 TSan 开关。

    Args:
        monkeypatch: 临时覆盖开关。
    """
    monkeypatch.delenv("ENDURANCE_TSAN", raising=False)
    totals = Counter(
        name for number in range(48) for name, _ in DRIVER["schedule"](number)
    )
    assert len([name for name in totals if name.endswith("-demo")]) == 8
    assert (
        totals["doctor"]
        == totals["stock-demo"]
        == totals["gradle-error"]
        == totals["gradle-fixed"]
        == 48
    )
    assert totals["self"] == totals["mypy"] == 24
    assert totals["ros-loopback"] == totals["cpp-demo"] == 12
    assert totals["release"] == 4 and not totals["tsan"]
    monkeypatch.setenv("ENDURANCE_TSAN", "1")
    assert "tsan" in dict(DRIVER["schedule"](0))


def test_resident(tmp_path):
    """真实执行同进程反例和失败后的正常检查。

    Args:
        tmp_path: 本轮隔离路径。
    """
    assert DRIVER["probe"](tmp_path) == [0, 1, 2, 0]


def test_gradle_failure_requires_evidence(tmp_path):
    """只有预期的类型错误算作成功，缺工具与快照变化不能通过。

    Args:
        tmp_path: 独立报告目录。
    """
    report = tmp_path / "reports" / "one"
    report.mkdir(parents=True)
    for name in ("report.html", "report.txt", "report.sarif"):
        (report / name).write_text("data")
    data = dict(
        results=[
            dict(id="gradle-build", status="error"),
            dict(id="java-static", status="pass"),
        ],
        source_unchanged=True,
        hashes={},
        exit_code=2,
    )
    (report / "report.json").write_text(json.dumps(data))
    log = report / "gradle-build.log"
    log.write_text("tool missing")
    assert not DRIVER["evidence"]("gradle-error", tmp_path, 2)[0]
    log.write_text("compileJava FAILED\nString cannot be converted to int")
    assert DRIVER["evidence"]("gradle-error", tmp_path, 2)[0]
    (report / "report.json").write_text(json.dumps(dict(data, source_unchanged=False)))
    assert not DRIVER["evidence"]("gradle-error", tmp_path, 2)[0]


def test_failed_round(tmp_path, monkeypatch):
    """前面一次失败不能被下一次成功覆盖。

    Args:
        tmp_path: 临时输出。
        monkeypatch: 隔离系统采样与外部工作负载。
    """
    (tmp_path / "revision").write_text("test")
    session = DRIVER["Session"](tmp_path, "smoke")
    session.record("resident", session.start, True, {})
    monkeypatch.setattr(session, "tick", str)
    from unittest.mock import Mock

    clock = Mock(wraps=session.run.__globals__["time"])
    clock.sleep.side_effect = AssertionError("冒烟测试不应进入定时等待")
    monkeypatch.setitem(session.run.__globals__, "time", clock)

    def simulate(name, argv):
        """模拟只有环境检查失败。

        Args:
            name: 计划任务名称。
            argv: 未实际执行的参数。
        """
        session.record(name, session.start, name != "doctor", argv)

    monkeypatch.setattr(session, "job", simulate)
    assert session.run() == 1
    result = json.loads((tmp_path / "summary.json").read_text())
    assert result["failures"] == {"doctor": 1} and result["rounds"] == 1


@pytest.mark.parametrize("case", ["stop", "disk"])
def test_aborted(tmp_path, monkeypatch, case):
    """手工停止和磁盘不足都不能写入通过。

    Args:
        tmp_path: 本轮目录。
        monkeypatch: 临时运行条件。
        case: 模拟中止类型。
    """
    (tmp_path / "revision").write_text("test")
    session = DRIVER["Session"](tmp_path, "start")
    if case == "stop":
        monkeypatch.setitem(session.tick.__globals__, "STOP", True)
    else:
        monkeypatch.setitem(session.tick.__globals__, "GIB", 10**19)
    assert session.run() == 2
    assert json.loads((tmp_path / "summary.json").read_text())["state"] == "未完成"


def test_full_clock(tmp_path, monkeypatch):
    """使用虚拟时钟验证 48 轮后仍采样到满 24 小时。

    Args:
        tmp_path: 独立报告目录。
        monkeypatch: 模拟调度时钟和单次任务，不实际等待。
    """
    from types import SimpleNamespace

    (tmp_path / "revision").write_text("test")
    state = {"now": 0}
    clock = SimpleNamespace(monotonic=lambda: state["now"], CLOCK_BOOTTIME=1)

    def advance(seconds):
        """只推进测试时间。

        Args:
            seconds: 调度器请求的等待秒数。
        """
        state["now"] += seconds

    def boot(kind):
        """读取模拟启动时钟。

        Args:
            kind: 时钟类型。
        """
        return state["now"]

    clock.clock_gettime = boot
    clock.sleep = advance
    monkeypatch.setitem(DRIVER["Session"].__init__.__globals__, "time", clock)
    session = DRIVER["Session"](tmp_path, "start")
    monkeypatch.setattr(session, "tick", str)
    session.record("resident", 0, True, {})
    starts = {}

    def task(name, argv):
        """执行一次模拟验收。

        Args:
            name: 任务标识。
            argv: 参数列表。
        """
        starts.setdefault(session.rounds, state["now"])
        session.record(name, state["now"], True, argv)
        advance(1)

    monkeypatch.setattr(session, "job", task)
    assert session.run() == 0
    assert 86400 <= state["now"] < 86402
    assert session.rounds == 48
    assert starts[0] == 0
    assert all(
        0 <= stamp - round_number * 1800 < 2 for round_number, stamp in starts.items()
    )
    assert session.counts["self"] == 24 and session.counts["release"] == 4


def test_service_usage(tmp_path, monkeypatch):
    """独立服务必须按 cgroup 统计，并容忍采样期间进程消失。

    Args:
        tmp_path: 模拟系统目录。
        monkeypatch: 把系统查询限制在模拟目录。
    """
    from unittest.mock import Mock

    env = DRIVER["usage"].__globals__
    monkeypatch.setitem(env, "STOP", False)
    DRIVER["stop"](15, None)
    assert env["STOP"]
    group = tmp_path / "sys/fs/cgroup/user/code-supervisor-endurance.service"
    group.mkdir(parents=True)
    proc = tmp_path / "proc"
    (proc / "self").mkdir(parents=True)
    (proc / "self/cgroup").write_text("0::/user/" + group.name)
    (group / "cgroup.procs").write_text("12 34")
    (group / "cpu.stat").write_text("usage_usec 2500000")
    (group / "memory.current").write_text("1295000")
    (group / "pids.current").write_text("7")
    (proc / "12/fd").mkdir(parents=True)
    (proc / "12/fd/1").touch()
    monkeypatch.setitem(
        env,
        "Path",
        Mock(side_effect=[group.parents[1], proc / "self/cgroup", proc, proc]),
    )
    assert DRIVER["usage"]() == dict(
        cpu_s=2.5, memory_mib=1.24, processes=2, threads=7, fds=1
    )
    (proc / "self/cgroup").write_text("0::/user/" + group.name + "::suffix")
    monkeypatch.setitem(
        env, "Path", Mock(side_effect=[group.parents[1], proc / "self/cgroup"])
    )
    with pytest.raises(RuntimeError, match="独立服务"):
        DRIVER["usage"]()


def test_command_selection(tmp_path, monkeypatch):
    """核对各类构建命令和隔离副本的依赖路径。

    Args:
        tmp_path: 示例与临时任务目录。
        monkeypatch: 进入模拟仓库。
    """
    monkeypatch.chdir(tmp_path)
    cmd = DRIVER["command"]
    assert cmd("release", ["pack"], tmp_path) == ["pack", str(tmp_path / "dist")]
    assert cmd("tool", ["tool"], tmp_path) == ["tool"]
    assert "--strict-scope" in cmd("ros-loopback", [], tmp_path)
    assert str(tmp_path) in cmd("self", [], tmp_path)
    assert "full" in cmd("exit-recovery", [], tmp_path)
    for name in [
        "gradle-error",
        "gradle-fixed",
        "frontend-demo-static",
        "contracts-demo",
        "twin-demo",
        "cpp-demo",
    ]:
        work = tmp_path / name
        source = tmp_path / "examples" / name.removesuffix("-static")
        source.mkdir(parents=True)
        (source / "alias").symlink_to("absent")
        args = cmd(name, [], work)
        if not name.startswith("gradle"):
            assert (work / "project/alias").is_symlink()
        assert ("--strict-scope" in args) == (name != "contracts-demo")
        assert ("--config" in args) == name.endswith("-static")
        assert ("full" in args) == name.endswith("-static")
        if name.startswith("gradle"):
            assert "--auto" in args
            code = (work / "project/src/main/java/Demo.java").read_text()
            assert ('"wrong"' in code) == (name == "gradle-error")
        elif name != "cpp-demo":
            parent = tmp_path if name == "contracts-demo" else source
            assert (work / "project/node_modules").readlink() == parent / "node_modules"


def test_evidence_selection(tmp_path):
    """失败的子命令必须有原始退出码和后续检查证据。

    Args:
        tmp_path: 临时任务报告目录。
    """
    evidence = DRIVER["evidence"]
    log = tmp_path / "run.log"
    log.write_text('[{"tool":"cc","available":true}]')
    assert evidence("doctor", tmp_path, 0) == (True, {"tools": ["cc"]})
    assert not evidence("doctor", tmp_path, 1)[0]
    assert evidence("release", tmp_path, 0)[0]
    folder = tmp_path / "reports/run"
    folder.mkdir(parents=True)
    for suffix in ("html", "txt", "sarif"):
        (folder / ("report." + suffix)).write_text("evidence")
    data = dict(
        exit_code=2,
        source_unchanged=True,
        hashes={},
        results=[
            dict(id="python-cleanup", status="pass"),
            dict(id="broken-job", status="error", returncode=17),
            dict(id="next-job", status="pass"),
        ],
    )
    path = folder / "report.json"
    path.write_text(json.dumps(data))
    assert evidence("exit-recovery", tmp_path, 2)[0]
    data["results"][1]["returncode"] = 18
    path.write_text(json.dumps(data))
    assert not evidence("exit-recovery", tmp_path, 2)[0]
    data.update(exit_code=0, results=[dict(id="tests", status="pass", tests=1)])
    path.write_text(json.dumps(data))
    assert evidence("self", tmp_path, 0)[0]
    for row in [
        dict(id="tests", status="fail", tests=1),
        dict(id="tests", status="pass"),
        dict(id="tests", status="pass", tests=0),
    ]:
        path.write_text(json.dumps(dict(data, results=[row])))
        assert not evidence("self", tmp_path, 0)[0]
    path.write_text(json.dumps(data))
    assert not evidence("gradle-fixed", tmp_path, 0)[0]
    artifact = tmp_path / "project/build/classes/java/main/Demo.class"
    artifact.parent.mkdir(parents=True)
    artifact.touch()
    assert evidence("gradle-fixed", tmp_path, 0)[0]
    (folder / "report.txt").write_text("")
    assert not evidence("self", tmp_path, 0)[0]


def test_sampling_windows(tmp_path, monkeypatch):
    """资源变化按两个窗口的中位数计算，空闲期连续六次多进程触发警告。

    Args:
        tmp_path: 运行目录。
        monkeypatch: 固定采样环境。
    """
    from types import SimpleNamespace
    from unittest.mock import Mock

    (tmp_path / "revision").write_text("test")
    session = DRIVER["Session"](tmp_path, "smoke")
    env = session.tick.__globals__
    session.initial = [dict(rss_mib=10, threads=1, open_fds=5)] * 60
    session.space = 11 * 1024**3
    clock = Mock()
    monkeypatch.setitem(env, "time", clock)
    monkeypatch.setitem(
        env,
        "shutil",
        SimpleNamespace(
            disk_usage=Mock(return_value=SimpleNamespace(free=6 * 1024**3))
        ),
    )
    monkeypatch.setitem(
        env,
        "usage",
        Mock(side_effect=[dict(cpu_s=2 * n, processes=2, errors=0) for n in range(60)]),
    )
    monkeypatch.setitem(
        env,
        "read_sample",
        Mock(return_value=(1, dict(rss_mib=75, threads=9, open_fds=38))),
    )
    monkeypatch.setitem(env, "probe", Mock(side_effect=ValueError("probe")))
    for index in range(60):
        now = session.start + index * 5
        clock.monotonic.return_value = now
        clock.clock_gettime.return_value = now + session.suspended
        session.tick("持续采样")
        if index == 0:
            assert not session.warnings
            session.space = 12 * 1024**3
        if index == 5:
            assert any("空闲期" in w for w in session.warnings)
        if index == 59:
            assert session.drift and session.peaks["cpu_percent"] == 40
        if index == 4:
            assert not any("空闲期" in w for w in session.warnings)
    monkeypatch.setitem(env, "probe", Mock(return_value={"ok": True}))
    clock.monotonic.return_value = session.start + 300
    clock.clock_gettime.return_value = session.start + 300 + session.suspended
    monkeypatch.setitem(env, "usage", Mock(return_value=dict(cpu_s=120, processes=1)))
    session.tick("完成")
    assert session.idle_samples == 0
    assert session.counts["resident"] == 6
    assert session.peaks["errors"] == 0
    assert (
        json.loads((tmp_path / "samples.jsonl").read_text().splitlines()[0])["free_gib"]
        == 6
    )
    monkeypatch.setitem(env, "usage", Mock(return_value=dict(cpu_s=122, processes=1)))
    clock.monotonic.return_value += 5
    clock.clock_gettime.return_value += 5
    session.tick("持续采样")
    assert session.idle_samples == 0
    assert session.errors["resident"] == 5
    assert session.peaks["cpu_percent"] == 40
    assert session.drift == dict(rss_mib=65, threads=8, open_fds=33)
    assert len(session.warnings) == 4
    assert any("空闲期" in w for w in session.warnings)
    assert not any("threads" in w for w in session.warnings)
    assert len((tmp_path / "samples.jsonl").read_text().splitlines()) == 62


def test_job_boundaries(tmp_path, monkeypatch):
    """检查任务基线变化、超时回收和失败时日志截取。

    Args:
        tmp_path: 证据目录。
        monkeypatch: 模拟子进程和时限。
    """
    from types import SimpleNamespace
    from unittest.mock import Mock

    (tmp_path / "revision").write_text("test")
    session = DRIVER["Session"](tmp_path, "smoke")
    env = session.job.__globals__
    child = Mock(returncode=0)
    child.poll.return_value = 0
    log_size = 0

    def launch(*args, **kwargs):
        """模拟稀疏日志和进程启动。

        Args:
            args: 程序参数。
            kwargs: 重定向的输出流和环境。
        """
        stream = kwargs["stdout"]
        stream.seek(log_size)
        stream.write(b"entry")
        return child

    launcher = Mock(side_effect=launch)
    monkeypatch.setitem(env, "subprocess", SimpleNamespace(Popen=launcher, STDOUT=-2))
    monkeypatch.setattr(session, "tick", Mock())
    monkeypatch.setitem(
        env, "evidence", Mock(side_effect=[(True, 1), (True, 2), ValueError("invalid")])
    )

    def setup(name, argv, work):
        """准备临时任务报告。

        Args:
            name: 任务名称。
            argv: 子进程参数。
            work: 临时工作目录。
        """
        folder = work / "reports/run"
        folder.mkdir(parents=True)
        (folder / "report.txt").write_text(name * 100000)
        return argv

    monkeypatch.setitem(env, "command", setup)
    for index in range(3):
        session.job("self", ["run"])
        if index == 0:
            assert not (tmp_path / "000-self.report.txt").exists()
    assert session.errors["self"] == 2
    assert session.baselines["self"] == 1
    assert (tmp_path / "000-self.report.txt").stat().st_size == 262144
    assert (tmp_path / "000-self.log").read_bytes() == b"entry"
    assert "changed" in (tmp_path / "events.jsonl").read_text()
    clock = Mock()
    clock.monotonic.return_value = session.start
    monkeypatch.setitem(env, "time", clock)
    child.poll.side_effect = [None, 0, 0]
    monkeypatch.setitem(env, "evidence", Mock(return_value=(True, 1)))
    session.job("self", ["run"])
    clock.sleep.assert_called_once_with(1)
    child.poll.side_effect = None
    child.poll.return_value = None
    child.poll.side_effect = [None, None, 0]
    session.end = session.start
    with pytest.raises(TimeoutError):
        session.job("self", ["run"])
    child.kill.assert_called_once()
    child.wait.assert_called_once()
    session.end = session.start + 2400
    for log_size in [64 * 1024**2 - 5, 64 * 1024**2 - 4]:
        if log_size == 64 * 1024**2 - 5:
            child.poll.side_effect = [None, 0, 0]
            session.job("self", ["run"])
        else:
            child.poll.side_effect = [None, None, 0]
            with pytest.raises(TimeoutError):
                session.job("self", ["run"])
    assert (tmp_path / "000-self.log").stat().st_size == 262144


def test_event_utf8(tmp_path):
    """事件流应追加可直接阅读的中文内容。

    Args:
        tmp_path: 临时事件目录。
    """
    path = tmp_path / "events"
    for task in ["等待", "完成"]:
        DRIVER["append"](path, dict(task=task))
    first, second = path.read_text().splitlines()
    assert "等待" in first and "完成" in second
