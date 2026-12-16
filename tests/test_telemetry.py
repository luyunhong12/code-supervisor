"""遥测字段类型、精度、完整性与顺序回归。"""

import pytest

from code_supervisor.tasks import CheckError
from code_supervisor.telemetry import compatible, inspect_frames


def test_dto_fields():
    """类型严格区分布尔和整数，跨语言整数不能丢失精度。"""
    assert compatible("int", 0)
    assert not compatible("int", True)
    assert not compatible("Long", 2**53)
    assert not compatible("Float", 1e100)
    assert not compatible("double", float("inf"))
    assert compatible("Boolean", False)
    assert compatible("String", "设备")
    with pytest.raises(CheckError):
        compatible("List", [])


def test_frames():
    """收发两端必须对应同一轮运行、相同字段和相同顺序。"""
    frames = [{"id": 1}, {"id": 2}]
    data = dict(run_id="now", emitted=frames, received=frames)
    args = ("Status.java", {"id": "Long"}, data)
    assert not inspect_frames(*args, "now")
    with pytest.raises(CheckError):
        inspect_frames(*args, "old")
    data["received"] = frames[::-1]
    assert inspect_frames(*args, "now")[0]["rule"] == "MESSAGE-ORDER"
    data["received"] = [{"ID": 1}, {"id": "2"}]
    assert len(inspect_frames(*args, "now")) == 3
    data["received"] = []
    with pytest.raises(CheckError):
        inspect_frames(*args, "now")
