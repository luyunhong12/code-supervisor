"""工程检测草稿与标量约束检查的端到端验证。"""

import pytest

from code_supervisor import adapters, cli, config


def test_detection(tmp_path, monkeypatch):
    """扫描混合工程，拒绝覆盖旧草稿和执行项目脚本。

    Args:
        tmp_path: 示例工程。
        monkeypatch: 入口参数替换器。
    """
    (tmp_path / "package.xml").write_text("<package><name>app</name></package>")
    (tmp_path / "CMakeLists.txt").write_text(
        "target_compile_features(app PUBLIC cxx_std_17)"
    )
    (tmp_path / "main.cpp").write_text("std::thread worker;")
    (tmp_path / "n.launch.py").write_text("raise RuntimeError()")
    (tmp_path / "a.yaml").write_text("period: 1")
    (tmp_path / "build").mkdir()
    (tmp_path / "build/package.xml").write_text("old")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["supervisor", "init", "--detect"])
    assert cli.main() == 0
    path = tmp_path / "supervisor.toml"
    data = config.load(tmp_path, path)
    assert data["settings"]["ros2-packages"]["paths"] == ["package.xml"]
    assert {"ros2-launch", "cpp-docs", "python-docs"} <= set(data["checks"])
    assert all(
        name in path.read_text() for name in ("cpp-thread", "C++17", "config-contracts")
    )
    assert data["required"]["full"] == ["tests"] and not data["commands"]
    path.write_text("keep")
    assert cli.main() == 2 and path.read_text() == "keep"


def test_empty(tmp_path, monkeypatch):
    """无可识别源码时不留下空配置。

    Args:
        tmp_path: 独立目录。
        monkeypatch: 入口参数替换器。
    """
    monkeypatch.setattr("sys.argv", ["supervisor", "init", str(tmp_path), "--detect"])
    assert cli.main() == 2
    assert not (tmp_path / "supervisor.toml").exists()


@pytest.mark.parametrize(
    "filename,body,status",
    [
        ("a.yaml", "node: {poll: 2, stale: 3, mode: slow}", "pass"),
        ("a.yaml", "node: {poll: 2, stale: 2, mode: slow}", "fail"),
        ("a.yaml", "node: {poll: 2, stale: 3, mode: invalid}", "fail"),
        ("a.yaml", "node: {poll: 0, stale: 3, mode: slow}", "fail"),
        ("a.yaml", "node: {poll: true, stale: 3, mode: slow}", "fail"),
        ("a.yaml", "node: {poll: .nan, stale: 3, mode: slow}", "fail"),
        ("a.yaml", "node: {poll: 2, poll: 1}", "error"),
        ("a.json", '{"node":{"poll":1,"poll":1}}', "error"),
        ("a.json", '{"node":{"poll":1,"stale":2,"mode":"fast"}}', "pass"),
        ("a.toml", '[node]\npoll=1\nstale=4\nmode="fast"', "pass"),
        ("a.toml", "[node]\nstale=3", "fail"),
    ],
)
def test_constraints(tmp_path, filename, body, status):
    """数值边界、跨字段关系和类型需全部通过。

    Args:
        tmp_path: 独立项目。
        filename: 输入文件。
        body: 文件内容。
        status: 预期结果。
    """
    (tmp_path / filename).write_text(body)
    name = "config-contracts"
    settings = {
        name: dict(
            config=filename,
            rules=[
                dict(path="node.poll", type="integer", min=1, max=10),
                dict(path="node.stale", type="number", gt="node.poll"),
                dict(path="node.mode", type="string", choices=["fast", "slow"]),
            ],
        )
    }
    adapters.validate_settings(settings)
    row = adapters.advanced_checks(
        tmp_path, dict(checks=[name], settings=settings), {}, tmp_path, "full", False
    )[0]
    assert row["status"] == status, row


@pytest.mark.parametrize(
    "rule",
    [
        dict(type="boolean", gt="b"),
        dict(type="integer", min=2, max=1),
        dict(type="number", min=float("inf")),
        dict(type="unknown"),
        dict(type="string", choices=[True]),
        dict(type="integer", expression="x>y"),
    ],
)
def test_config_validation(rule):
    """无效规则必须在运行前拒绝。

    Args:
        rule: 非法规则。
    """
    with pytest.raises(ValueError):
        adapters.validate_settings(
            {"config-contracts": dict(config="a.yaml", rules=[dict(path="a", **rule)])}
        )
