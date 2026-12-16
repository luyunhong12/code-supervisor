"""维护脚本的副本保护、验收状态、生成配置与文档映射契约。"""

import json
from pathlib import Path
import runpy
from types import SimpleNamespace
import sys
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]


def script(name):
    """加载脚本而不执行其命令行入口。

    Args:
        name: scripts 目录中的脚本名称。
    """
    return runpy.run_path(str(ROOT / "scripts" / name))


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"complete": True, "results": {}},
        {"complete": True, "results": []},
        {"complete": False, "results": {"a": {"passed": True}}, "passed": True},
        {"complete": True, "results": {"a": True}, "passed": True},
        {"complete": True, "results": {"a": {"passed": 1}}, "passed": True},
        {"complete": True, "results": {"a": {"passed": True}}, "passed": 1},
        {"complete": True, "results": {"a": {"passed": False}}, "passed": True},
    ],
)
def test_carriage_summary_rejects_incomplete(data):
    """不完整、非布尔和矛盾结果不能转换为成功证据。

    Args:
        data: 无效的车辆汇总。
    """
    with pytest.raises(ValueError):
        script("carriage_suite.py")["convert_summary"](data)


@pytest.mark.parametrize(
    "code,passed,count,expected",
    [
        (0, True, 1, 0),
        (1, False, 1, 1),
        (1, True, 1, None),
        (0, True, 0, None),
        (0, True, 2, None),
    ],
)
def test_carriage_main_protocol(tmp_path, monkeypatch, code, passed, count, expected):
    """仅在副本执行，保留唯一汇总与退出码的一致性，不启动 ROS。

    Args:
        tmp_path: 独立副本目录。
        monkeypatch: 命令与环境替换器。
        code: 模拟构建验收退出码。
        passed: 模拟工况结果。
        count: 模拟汇总文件数量。
        expected: 预期返回值，None 表示拒绝结果。
    """
    module = script("carriage_suite.py")
    main = module["main"]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["carriage", "code", str(tmp_path / "result.json")])
    with pytest.raises(ValueError, match="仅允许"):
        main()
    (tmp_path / "supervisor-copy.json").write_text("{}")
    monkeypatch.setenv("PYTHONPATH", "must-not-leak")

    def run(command, **kwargs):
        """模拟构建结束后的输出目录。

        Args:
            command: 固定 shell 程序及位置参数。
            kwargs: 工作目录、环境与退出码处理选项。
        """
        assert command[:2] == ["bash", "-c"] and command[-2] == "code"
        assert kwargs["cwd"] == tmp_path and kwargs["check"] is False
        assert not set(kwargs["env"]) & {
            "PYTHONPATH",
            "AMENT_PREFIX_PATH",
            "CMAKE_PREFIX_PATH",
            "COLCON_PREFIX_PATH",
            "LD_LIBRARY_PATH",
            "ROS_PACKAGE_PATH",
        }
        for index in range(count):
            folder = tmp_path / ".generated/carriage-acceptance" / str(index)
            folder.mkdir(parents=True)
            (folder / "summary.json").write_text(
                json.dumps(
                    dict(
                        complete=True,
                        passed=passed,
                        results={"中文工况": {"passed": passed}},
                        run_id="run",
                    )
                )
            )
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(main.__globals__["subprocess"], "run", run)
    if expected is None:
        with pytest.raises(ValueError):
            main()
    else:
        assert main() == expected
        text = (tmp_path / "result.json").read_text()
        assert "中文工况" in text
        assert json.loads(text) == dict(
            checks={"中文工况": passed}, source_run_id="run"
        )
    folder = tmp_path / ".generated/carriage-acceptance"
    folder.mkdir(parents=True, exist_ok=True)
    with pytest.raises(ValueError, match="旧验收"):
        main()


def test_prepare_creates_parent_and_refuses_overwrite(tmp_path, monkeypatch):
    """生成目录可包含新父目录；再次运行不得复用旧输出。

    Args:
        tmp_path: 输入工程和验收副本根目录。
        monkeypatch: 参数替换器。
    """
    import tomllib

    root = tmp_path / "project"
    for name in ["src/pkg/config", "tools", "model", "docs"]:
        (root / name).mkdir(parents=True)
    (root / "src/pkg/config/params.yaml").write_text("x: 1")
    (root / "src/pkg/node.py").write_text("")
    (root / "tools/check.py").write_text("")
    for name in ["pyproject.toml", "pytest.ini"]:
        (root / name).write_text("")
    output = tmp_path / "new/child"
    monkeypatch.setattr(
        "sys.argv", ["prepare", str(root), str(output), "--suite", "experimental"]
    )
    main = script("prepare_carriage.py")["main"]
    main()
    work = output / "workspace"
    cfg = tomllib.loads((work / "supervisor.toml").read_text())
    assert cfg["settings"]["parameter-docs"]["paths"] == ["src/pkg/config"]
    assert cfg["settings"]["dryer"]["files"] == ["src/pkg/node.py", "tools/check.py"]
    assert cfg["settings"]["acceptance"]["argv"][-2] == "experimental"
    cfg = tomllib.loads((work / "supervisor-brake.toml").read_text())
    for name in [
        "cpp-build",
        "clang-tidy",
        "cpp-coverage",
        "cpp-sanitizers",
        "cpp-mutation",
    ]:
        assert cfg["settings"][name]["cmake_source"] == "supervisor-native"
    assert cfg["settings"]["cpp-mutation"]["max_mutants"] == 200
    assert cfg["settings"]["cpp-coverage"]["files"] == [
        "src/carriage_control/native/brake_law.hh"
    ]
    with pytest.raises(FileExistsError):
        main()


@pytest.mark.parametrize("missing", [False, True])
def test_prepare_keeps_documentation_mapping(tmp_path, monkeypatch, missing):
    """文档随副本复制并被配置引用，声明存在但文件缺失时明确失败。

    Args:
        tmp_path: 最小车辆工程与隔离输出目录。
        monkeypatch: 临时命令行参数。
        missing: 是否故意省略被引用的Markdown文件。
    """
    root = tmp_path / "project"
    for name in ["src/demo/config", "tools", "model", "docs", "supervisor"]:
        (root / name).mkdir(parents=True)
    for name in ["pyproject.toml", "pytest.ini"]:
        (root / name).write_text("")
    (root / "src/demo/config/data.json").write_text('{"x":1}')
    if not missing:
        (root / "docs/data.md").write_text("| /x | 输入，无量纲。 |")
    (root / "supervisor/parameters.toml").write_text(
        '[settings.parameter-docs.documentation]\n"src/demo/config/data.json"="docs/data.md"\n'
    )
    script_path = Path(__file__).resolve().parents[1] / "scripts/prepare_carriage.py"
    module = runpy.run_path(str(script_path))
    output = tmp_path / "audit"
    monkeypatch.setattr(sys, "argv", [str(script_path), str(root), str(output)])
    if missing:
        with pytest.raises(ValueError, match="缺少参数说明"):
            module["main"]()
        return
    module["main"]()
    work = output / "workspace"
    config = tomllib.loads((work / "supervisor.toml").read_text())
    assert config["settings"]["parameter-docs"]["documentation"] == {
        "src/demo/config/data.json": "docs/data.md"
    }
    assert (work / "docs/data.md").read_bytes() == (root / "docs/data.md").read_bytes()
    assert json.loads((work / "supervisor-copy.json").read_text())["origin"] == str(
        root
    )


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "old",
        "profile",
        "changed",
        "config",
        "inputs",
        "hashes",
        "omitted",
        "duplicate",
        "not-run",
        "missing",
        "failed",
        "boolean",
        "outside",
        "multiple",
        "missing-report",
    ],
)
def test_example_summary(tmp_path, monkeypatch, fault):
    """对照本轮独立副本与原项目，拒绝不完整或过时的通过报告。

    Args:
        tmp_path: 最小测试工程。
        monkeypatch: 固定本次测试工程列表。
        fault: 注入的报告偏差。
    """
    import hashlib
    from code_supervisor.inventory import project_inventory

    functions = script("verify_example_reports.py")
    summary = functions["summarize"]
    monkeypatch.setitem(summary.__globals__, "DEMOS", ("python-demo",))
    source = tmp_path / "python-demo"
    source.mkdir()
    work = tmp_path / "work"
    out = tmp_path / "output"
    folder = out / source.name / "run"
    folder.mkdir(parents=True)
    config = source / "supervisor.toml"
    config.write_text(
        'version=1\nname="test"\nsource=["a.py"]\nchecks=["python-docs"]\n'
    )
    (source / "a.py").write_text('"""示例。"""')
    if fault == "outside":
        (source / "b.py").write_text("pass")
    files = {"a.py": "python"}
    inventory = project_inventory(source, dict(exclude=[]), files, out)
    report = dict(
        root=str(work / source.name),
        profile="deep",
        source_unchanged=True,
        exit_code=0,
        config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(),
        files=files,
        hashes={"a.py": inventory["input_hashes"]["a.py"]},
        inventory=inventory,
        results=[dict(id="python-docs", status="pass")],
    )
    if fault == "old":
        report["root"] = "old"
    elif fault == "profile":
        report["profile"] = "quick"
    elif fault == "changed":
        report["source_unchanged"] = False
    elif fault == "config":
        report["config_sha256"] = "old"
    elif fault == "inputs":
        inventory["input_hashes"].clear()
    elif fault == "hashes":
        report["hashes"] = {}
    elif fault == "omitted":
        report["files"] = {}
    elif fault == "duplicate":
        report["results"] *= 2
    elif fault == "not-run":
        report["results"][0]["status"] = "not-run"
    elif fault == "missing":
        report["results"] = []
    elif fault == "failed":
        report["exit_code"] = 1
    elif fault == "boolean":
        report["exit_code"] = False
    elif fault == "multiple":
        (folder.parent / "extra").mkdir()
        (folder.parent / "extra/report.json").write_text("{}")
    if fault != "missing-report":
        (folder / "report.json").write_text(json.dumps(report))
    assert summary(tmp_path, work, out) == (0 if fault == "none" else 2)
    data = json.loads((out / "summary.json").read_text())
    assert data["passed_checks"] == data["selected_files"] == int(fault == "none")
    assert bool(data["errors"]) == (fault != "none")


@pytest.mark.parametrize("threads,expected", [(2, True), (1, False)])
def test_ros_callback_overlap(monkeypatch, threads, expected):
    """两个独立订阅必须真实重叠，串行排队不能冒充并发。

    Args:
        monkeypatch: 仅替换 ROS 订阅注册接口。
        threads: 线程池大小。
        expected: 是否应通过重叠判定。
    """
    from concurrent.futures import ThreadPoolExecutor

    probe = script("ros_loopback/ros_loopback_probe.py")
    monkeypatch.setitem(
        sys.modules,
        "rclpy.callback_groups",
        SimpleNamespace(MutuallyExclusiveCallbackGroup=object),
    )
    callbacks = {}
    futures = []

    def subscribe(message, topic, callback, depth, callback_group):
        """保留独立回调组及其接收函数。

        Args:
            message: 消息构造器。
            topic: 本轮话题。
            callback: 订阅回调。
            depth: 队列深度。
            callback_group: 所属互斥组。
        """
        assert topic.startswith("/supervisor_probe_") and depth == 1
        assert message is SimpleNamespace
        callbacks[callback_group] = callback

    def publish(sample):
        """向每个回调分发同一条消息。

        Args:
            sample: 本轮消息。
        """
        futures.extend(pool.submit(callback, sample) for callback in callbacks.values())

    def publisher(*args):
        """按注册数量报告已匹配订阅。

        Args:
            args: 发布接口参数。
        """
        return SimpleNamespace(
            get_subscription_count=callbacks.__len__, publish=publish
        )

    def spin(timeout_sec):
        """在有界时间内等候工作线程。

        Args:
            timeout_sec: 每轮最长等候秒数。
        """
        from concurrent.futures import wait

        wait(futures, timeout=timeout_sec)

    with ThreadPoolExecutor(max_workers=threads) as pool:
        row = probe["exchange"](
            SimpleNamespace(create_publisher=publisher),
            SimpleNamespace(create_subscription=subscribe),
            SimpleNamespace(spin_once=spin),
            SimpleNamespace,
        )
    assert row["checks"] == dict(discovered=True, overlap=expected)
    assert row["metrics"]["callback_threads"] == (2 if expected else 0)


def test_tsan_controls():
    """两类 TSan 对照的日志与退出码必须匹配，运行库失败需单独识别。"""
    classify = script("verify_tsan.py")["classify"]
    race = "WARNING: ThreadSanitizer: data race"
    assert classify("sync", 0, "")["matched"]
    assert classify("race", 66, race)["matched"]
    assert not classify("race", 0, "")["matched"]
    assert not classify("sync", 0, race)["matched"]
    assert not classify("race", 66, race + " unexpected memory mapping")["matched"]
    assert not classify("race", -11, "")["matched"]


def test_tsan_script(monkeypatch, capsys):
    """程序必须执行两个对照各三次，工具缺失时不能通过。

    Args:
        monkeypatch: 临时替换子进程边界。
        capsys: 捕获结构化报告。
    """
    probe = script("verify_tsan.py")
    calls = []

    def run(argv, **kwargs):
        """模拟两个对照的真实返回协议。

        Args:
            argv: 编译或测试命令。
            kwargs: 子进程附加选项。
        """
        calls.append(argv)
        if argv[0].endswith("/race"):
            return SimpleNamespace(
                returncode=66, stdout="WARNING: ThreadSanitizer: data race"
            )
        if argv[0] == "missing":
            raise FileNotFoundError("missing")
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(probe["subprocess"], "run", run)
    monkeypatch.setattr(sys, "argv", ["verify_tsan"])
    assert probe["main"]() == 0
    assert (
        len(calls) == 8
        and len(json.loads(capsys.readouterr().out)["observations"]) == 6
    )
    monkeypatch.setattr(sys, "argv", ["verify_tsan", "--compiler", "missing"])
    assert probe["main"]() == 2
    assert not json.loads(capsys.readouterr().out)["passed"]
    monkeypatch.setattr(sys, "argv", ["verify_tsan", "--rounds", "0"])
    with pytest.raises(SystemExit):
        probe["main"]()
