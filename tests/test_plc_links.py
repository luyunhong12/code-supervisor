"""核对 PLC 通信重试、时限和未恢复状态。"""

import pytest

from code_supervisor.acceptance import plc_reconnects
from code_supervisor.adapters import validate_settings
from code_supervisor.tasks import CheckError


@pytest.mark.parametrize(
    "end,rule", [(110, None), (111, "PLC-RECONNECT-TIMEOUT"), (None, "PLC-OFFLINE")]
)
def test_link(end, rule):
    """从第一次异常起计时，不能按最后一次重试计时。

    Args:
        end: 再次在线的毫秒数。
        rule: 预期诊断。
    """
    links = {"demo": dict(max_reconnect_ms=100, min_reconnects=1)}
    validate_settings({"acceptance": {"plc_links": links}})
    rows = [
        dict(state=s, at_ms=t)
        for t, s in [
            (0, "ONLINE"),
            (10, "TIMEOUT"),
            (30, "DISCONNECTED"),
            (90, "BACKOFF"),
        ]
    ]
    if end is not None:
        rows.append(dict(state="ONLINE", at_ms=end))
    issues = []
    stats = plc_reconnects({"plc_links": {"demo": rows}}, links, issues)
    assert stats["demo"]["reconnect_ms"] == ([] if end is None else [end - 10])
    assert [i["rule"] for i in issues] == ([rule] if rule else [])


@pytest.mark.parametrize(
    "events",
    [
        [],
        [(1, "BACKOFF")],
        [(1, "ONLINE")],
        [(0, "ONLINE"), (1, "UNKNOWN")],
        [(0, "ONLINE"), (0, "TIMEOUT")],
        [(False, "ONLINE")],
    ],
)
def test_incomplete_link(events):
    """拒绝无效时间、未知状态和未发生的恢复。

    Args:
        events: 缺少有效重连的事件。
    """
    links = {"demo": dict(max_reconnect_ms=100, min_reconnects=1)}
    rows = [dict(state=s, at_ms=t) for t, s in events]
    with pytest.raises(CheckError):
        plc_reconnects({"plc_links": {"demo": rows}}, links, [])
    with pytest.raises(ValueError):
        validate_settings(
            {
                "stability": {
                    "plc_links": {"demo": dict(max_reconnect_ms=True, min_reconnects=1)}
                }
            }
        )


@pytest.mark.parametrize("name", ["acceptance", "stability", "resource-monitor"])
def test_invalid_phase(name):
    """分段时限必须对应总时限，拒绝拼错场景。

    Args:
        name: 支持恢复证据的检查名称。
    """
    for key in ("detection_ms", "restore_ms"):
        with pytest.raises(ValueError, match=key):
            validate_settings(
                {name: {"recovery_ms": {"link": 100}, key: {"links": 50}}}
            )


def test_phases():
    """总时间合格时仍应报告两个阶段各自的超时，等于上限应通过。"""
    from code_supervisor.acceptance import recovery_evidence

    data = {
        "recovery": {
            "link": [
                dict(fault_ms=0, detected_ms=20, recovered_ms=25),
                dict(fault_ms=30, detected_ms=32, recovered_ms=50),
            ]
        }
    }
    options = dict(
        recovery_ms={"link": 25},
        min_recoveries={"link": 2},
        detection_ms={"link": 19},
        restore_ms={"link": 17},
    )
    issues = []
    result = recovery_evidence(data, options, issues)
    assert result == dict(
        recovery_ms={"link": 25}, detection_ms={"link": 20}, restore_ms={"link": 18}
    )
    assert len(issues) == 2
    assert "第 1 次检测耗时" in issues[0]["message"]
    assert "第 2 次检测后恢复" in issues[1]["message"]
    issues.clear()
    recovery_evidence(data, result, issues)
    assert not issues


def test_injected_timeout(tmp_path):
    """实际触发本机套接字超时，确认恢复后仍能发现检测超限。

    Args:
        tmp_path: 隔离工程。
    """
    from code_supervisor.acceptance import stability

    (tmp_path / "probe.py").write_text("""import json, socket, sys, time
from pathlib import Path
reader, writer = socket.socketpair()
with reader, writer:
    reader.settimeout(0.01)
    start = time.monotonic()
    try:
        reader.recv(1)
    except TimeoutError:
        detected = time.monotonic()
    else:
        raise RuntimeError("expected timeout")
    writer.sendall(b"x")
    reader.settimeout(1)
    ok = reader.recv(1) == b"x"
    finish = time.monotonic()
sample = dict(fault_ms=0, detected_ms=(detected-start)*1000, recovered_ms=(finish-start)*1000)
Path(sys.argv[1]).write_text(json.dumps(dict(checks=dict(returned=ok), metrics=dict(events=1), recovery=dict(pause=sample))))
""")
    options = dict(
        inputs=["probe.py"],
        argv=["{python}", "probe.py", "{report}"],
        report="events.json",
        rounds=2,
        limits={"events": 1},
        recovery_ms={"pause": 30000},
        detection_ms={"pause": 0},
    )
    output = tmp_path / "run"
    output.mkdir()
    result = stability(tmp_path, {"probe.py": "python"}, options, output)
    assert result["status"] == "fail"
    assert len(result["findings"]) == 2
    assert all("检测耗时" in issue["message"] for issue in result["findings"])
    assert 0 < result["detection_ms"]["pause"] <= result["recovery_ms"]["pause"]
