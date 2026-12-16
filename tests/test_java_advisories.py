"""Maven 公告查询授权和证据测试。"""

from io import BytesIO
from unittest.mock import Mock

import pytest

from code_supervisor.adapters import validate_settings
from code_supervisor.java_advisories import query_osv, vulnerabilities
from code_supervisor.tasks import CheckError


def test_public_groups(tmp_path, monkeypatch):
    """传递依赖未授权不能发送任何坐标，公告需定位到模块。

    Args:
        tmp_path: 模拟 Maven 输出目录。
        monkeypatch: 替换网络和 Maven 入口。
    """
    mock = Mock(return_value=BytesIO(b'{"results":[{},{"vulns":[{"id":"TEST-1"}]}]}'))
    monkeypatch.setattr("code_supervisor.java_advisories.urlopen", mock)
    monkeypatch.setattr(
        "code_supervisor.java_advisories.run_maven",
        Mock(return_value=(tmp_path, {"status": "pass"})),
    )
    (tmp_path / "target").mkdir()
    (tmp_path / "target/supervisor-tree.json").write_text(
        '{"artifactId":"project","children":[{"groupId":"a","artifactId":"a","version":"1","children":[{"groupId":"b","artifactId":"b","version":"2"}]}]}'
    )
    options = {"public_groups": ["a"]}
    args = (tmp_path, {"src/main/java/A.java": "java"}, options, tmp_path)
    with pytest.raises(CheckError, match="未授权"):
        vulnerabilities(*args)
    mock.assert_not_called()
    options["public_groups"].append("b")
    result = vulnerabilities(*args)
    assert result["status"] == "fail"
    assert "b:b 2" in result["findings"][0]["message"]
    with pytest.raises(ValueError):
        validate_settings({"java-vulnerabilities": {"public_groups": "a"}})


@pytest.mark.parametrize(
    "response", [b'{"results":[]}', b'{"results":[{"next_page_token":"more"}]}']
)
def test_incomplete_query(response, monkeypatch):
    """拒绝不完整的接口结果。

    Args:
        response: 模拟 OSV 接口响应。
        monkeypatch: 替换网络请求。
    """
    monkeypatch.setattr(
        "code_supervisor.java_advisories.urlopen", Mock(return_value=BytesIO(response))
    )
    with pytest.raises(CheckError):
        query_osv([("a:b", "1")], 10)
