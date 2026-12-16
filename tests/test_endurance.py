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

    def task(name, argv):
        """执行一次模拟验收。

        Args:
            name: 任务标识。
            argv: 参数列表。
        """
        session.record(name, state["now"], True, argv)
        advance(1)

    monkeypatch.setattr(session, "job", task)
    assert session.run() == 0
    assert 86400 <= state["now"] < 86402
    assert session.rounds == 48
    assert session.counts["self"] == 24 and session.counts["release"] == 4
