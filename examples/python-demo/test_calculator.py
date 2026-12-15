"""保护位移数值，并用性质测试验证平移不变性。"""

import pytest
from hypothesis import given, strategies as st
from calculator import displacement
from distance import distance


@pytest.mark.parametrize("start,end,expected", [(1, 3, 2), (3, 1, -2), (2, 2, 0)])
def test_displacement(start, end, expected):
    """不同方向和相同坐标均产生正确位移。"""
    assert displacement(start, end) == expected


@given(st.integers(-1000, 1000), st.integers(-1000, 1000), st.integers(-1000, 1000))
def test_translation(start, end, offset):
    """同时平移两个坐标不改变位移。"""
    assert displacement(start + offset, end + offset) == displacement(start, end)


@pytest.mark.parametrize(
    "start,end,expected", [(1, 3, 2), (3, 1, 2), (-1.5, 2, 3.5), (2, 2, 0)]
)
def test_distance(start, end, expected):
    """距离非负且交换起终点后保持不变。

    Args:
        start: 起点坐标，单位 m。
        end: 终点坐标，单位 m。
        expected: 预期距离，单位 m。
    """
    assert distance(start, end) == distance(end, start) == expected
