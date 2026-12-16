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
