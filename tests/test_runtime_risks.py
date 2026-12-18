"""检查回调阻塞定位与资源采样的通过条件。"""

import json
from pathlib import Path

import pytest

from code_supervisor.adapters import advanced_checks, validate_settings


@pytest.mark.parametrize(
    "source,language,status,count",
    [
        ("def cb():\n time.sleep(1)\nnode.create_timer(1, cb)", "python", "fail", 1),
        (
            "node.create_subscription(T,'a',lambda x: worker.join(),10)",
            "python",
            "fail",
            1,
        ),
        (
            "async def cb():\n def nested(): time.sleep(1)\n await asyncio.sleep(1)\n os.path.join(a,b)\n ''.join(parts)\nnode.create_service(T,'a',callback=cb)",
            "python",
            "pass",
            0,
        ),
        ("def cb(): pass\nnode.create_timer(1, external.cb)", "python", "error", 0),
        ("time.sleep(1)", "python", "error", 0),
        (
            "void f(){n->create_wall_timer(d, [](){ std::this_thread::sleep_for(d); future.wait(); });}",
            "cpp",
            "fail",
            2,
        ),
        (
            "void f(){n->create_service<T>(s, [](){ /* wait(); */ auto g=[](){wait();}; });}",
            "cpp",
            "pass",
            0,
        ),
        ("void f(){n->create_subscription<T>(s,10,cb);}", "cpp", "error", 0),
    ],
)
def test_callbacks(tmp_path, source, language, status, count):
    """只检查直接调用，未知注册点不得通过。

    Args:
        tmp_path: 独立目录。
        source: 源代码。
        language: 文件语言。
        status: 预期结果。
        count: 预期阻塞点个数。
    """
    name = "node.py" if language == "python" else "node.cpp"
    (tmp_path / name).write_text(source)
    row = advanced_checks(
        tmp_path,
        dict(checks=["ros2-callbacks"]),
        {name: language},
        tmp_path,
        "full",
        False,
    )[0]
    assert row["status"] == status, row
    assert [item["rule"] for item in row.get("findings", [])] == [
        "ROS-BLOCKING"
    ] * count


def measure(root, body, enabled=True, **options):
    """通过真实适配器执行短时负载。

    Args:
        root: 测试工程。
        body: 脚本内容。
        enabled: 是否授权。
        options: 覆盖默认配置。
    """
    (root / "measure.py").write_text(body)
    name = "resource-monitor"
    settings = {
        name: dict(
            inputs=["measure.py"],
            argv=["{python}", "measure.py"],
            limits={"threads": 10},
            interval_ms=20,
            min_seconds=0.05,
            timeout=3,
        )
        | options
    }
    validate_settings(settings)
    return advanced_checks(
        root,
        dict(checks=[name], settings=settings),
        {"measure.py": "python"},
        root,
        "deep",
        enabled,
    )[0]


@pytest.mark.parametrize("limit,status", [(1, "fail"), (10, "pass")])
def test_peak(tmp_path, limit, status):
    """逐条核对证据与线程峰值。

    Args:
        tmp_path: 独立目录。
        limit: 允许的线程数。
        status: 预期状态。
    """
    row = measure(
        tmp_path,
        "import threading,time\nt=threading.Thread(target=time.sleep,args=(0.35,))\nt.start()\nt.join()",
        limits={"threads": limit},
    )
    assert row["status"] == status, row
    samples = [
        json.loads(line) for line in Path(row["evidence"]).read_text().splitlines()
    ]
    assert len(samples) == row["samples"] >= 2
    assert row["peaks"]["threads"] >= 2
    assert set(row["peaks"]) == {"threads", "rss_mib", "open_fds", "cpu_percent"}
    for key, value in row["peaks"].items():
        assert value == max(sample[key] for sample in samples)
    assert [item["rule"] for item in row["findings"]] == (
        ["RESOURCE-LIMIT"] if limit == 1 else []
    )


def test_sampling_guard(tmp_path):
    """未授权时不创建副本，时长不足也不能通过。

    Args:
        tmp_path: 独立目录。
    """
    assert measure(tmp_path, "pass", enabled=False)["status"] == "not-run"
    assert not (tmp_path / "resource-monitor").exists()
    row = measure(tmp_path, "import time; time.sleep(0.15)", min_seconds=2)
    assert row["status"] == "error" and "采样不足" in row["reason"]


@pytest.mark.parametrize("body", ["raise SystemExit(1)", "import time; time.sleep(30)"])
def test_process_error(tmp_path, body):
    """超时或异常退出保留错误状态。

    Args:
        tmp_path: 独立目录。
        body: 失败脚本。
    """
    row = measure(tmp_path, body, timeout=1)
    assert row["status"] == "error"
    assert row.get("returncode") == 1 or "已终止进程组" in row["reason"]


@pytest.mark.parametrize(
    "options",
    [
        dict(limits={}),
        dict(limits={"threads": -1}),
        dict(limits={"rss": 1}),
        dict(limits={"open_fds": float("nan")}),
        dict(interval_ms=1),
        dict(min_seconds=3),
        dict(inputs=[]),
    ],
)
def test_invalid_limits(tmp_path, options):
    """拒绝无效的测量配置。

    Args:
        tmp_path: 独立目录。
        options: 无效参数。
    """
    with pytest.raises(ValueError):
        measure(tmp_path, "pass", **options)


@pytest.mark.parametrize(
    "values,expected",
    [
        ([1, 1, 99, 1, 1, 1, 1, 1, 1], 0),
        ([2, 2, 2, 3, 3, 3, 4, 4, 4, 8, 8, 8], 5),
        ([1, 1, 1, 4, 4, 4, 3, 3, 3], 0),
    ],
)
def test_growth_windows(tmp_path, values, expected):
    """单点尖峰和回落不作持续增长，检查后续窗口。

    Args:
        tmp_path: 独立目录。
        values: 各次采样。
        expected: 最大持续增量。
    """
    from code_supervisor.resources import growth_summary

    path = tmp_path / "series.jsonl"
    path.write_text("".join(json.dumps(dict(threads=v)) + "\n" for v in values))
    assert growth_summary(path, {"threads": 1}, 3)["threads"]["increase"] == expected


def test_leaking_files(tmp_path):
    """峰值正常但持续打开文件也应阻断。

    Args:
        tmp_path: 独立目录。
    """
    row = measure(
        tmp_path,
        "import time\nfiles=[]\nfor i in range(35):\n files.append(open(__file__))\n time.sleep(0.02)",
        limits={"open_fds": 100},
        growth_limits={"open_fds": 1},
        window_samples=4,
    )
    assert row["status"] == "fail", row
    assert [issue["rule"] for issue in row["findings"]] == ["RESOURCE-GROWTH"]
    assert row["growth"]["open_fds"]["increase"] > 1


def test_short_growth(tmp_path):
    """总时长足够时也须有三个窗口。

    Args:
        tmp_path: 独立目录。
    """
    row = measure(
        tmp_path,
        "import time; time.sleep(0.2)",
        growth_limits={"threads": 0},
        window_samples=20,
    )
    assert row["status"] == "error" and "窗口" in row["reason"]


@pytest.mark.parametrize(
    "source,status",
    [
        ("with a,b: pass\nwith b,a: pass", "fail"),
        ("with a:\n with b: pass\nwith a,b: pass", "pass"),
        ("async def f():\n async with a,b: pass\n async with b,a: pass", "fail"),
        ("with a:\n def f():\n  with b: pass\nwith b,a: pass", "pass"),
        ("with a: pass", "error"),
    ],
)
def test_locks(tmp_path, source, status):
    """定位锁顺序环，隔离函数体并拒绝遗漏配置锁。

    Args:
        tmp_path: 独立目录。
        source: 示例程序。
        status: 预期状态。
    """
    (tmp_path / "locks.py").write_text(source)
    name = "python-lock-order"
    settings = {name: dict(locks=["a", "b"])}
    validate_settings(settings)
    row = advanced_checks(
        tmp_path,
        dict(checks=[name], settings=settings),
        {"locks.py": "python"},
        tmp_path,
        "full",
        False,
    )[0]
    assert row["status"] == status, row
    if status == "fail":
        assert [issue["rule"] for issue in row["findings"]] == ["LOCK-CYCLE"] * 2


@pytest.mark.parametrize(
    "events,status",
    [
        (dict(fault_ms=10, detected_ms=12, recovered_ms=30), "pass"),
        (dict(fault_ms=10, detected_ms=12, recovered_ms=31), "fail"),
        (dict(fault_ms=10, detected_ms=9, recovered_ms=11), "error"),
        (dict(fault_ms=False, detected_ms=9, recovered_ms=11), "error"),
        (None, "error"),
    ],
)
def test_recovery(tmp_path, events, status):
    """验证故障恢复顺序、时限及每轮证据。

    Args:
        tmp_path: 独立目录。
        events: 模拟事件记录。
        status: 预期状态。
    """
    data = dict(
        checks=dict(ready=True), metrics=dict(delay=1), recovery=dict(reconnect=events)
    )
    (tmp_path / "report.py").write_text(
        f"import pathlib,sys\npathlib.Path(sys.argv[1]).write_text({json.dumps(data)!r})"
    )
    name = "stability"
    settings = {
        name: dict(
            inputs=["report.py"],
            argv=["{python}", "report.py", "{report}"],
            report="run.json",
            limits={"delay": 2},
            rounds=2,
            recovery_ms={"reconnect": 20},
        )
    }
    validate_settings(settings)
    row = advanced_checks(
        tmp_path,
        dict(checks=[name], settings=settings),
        {"report.py": "python"},
        tmp_path,
        "stability",
        True,
    )[0]
    assert row["status"] == status, row
    if status == "fail":
        assert row["recovery_ms"] == {"reconnect": 21}
        assert [issue["rule"] for issue in row["findings"]] == ["RECOVERY-TIMEOUT"] * 2


@pytest.mark.parametrize(
    "name,settings",
    [
        ("python-lock-order", dict(locks=["a", "a"])),
        ("stability", dict(recovery_ms={"timeout": -1})),
        (
            "resource-monitor",
            dict(
                inputs=["a"],
                argv=["a"],
                min_seconds=1,
                limits={"threads": 1},
                growth_limits={"cpu_percent": 1},
            ),
        ),
        (
            "resource-monitor",
            dict(
                inputs=["a"],
                argv=["a"],
                min_seconds=1,
                limits={"threads": 1},
                window_samples=5,
            ),
        ),
    ],
)
def test_risk_settings(name, settings):
    """拒绝错误阈值与无效窗口。

    Args:
        name: 检查器。
        settings: 错误配置。
    """
    with pytest.raises(ValueError):
        validate_settings({name: settings})


def test_runtime_gaps():
    """仅测量峰值不能消除趋势和恢复检查缺口。"""
    from code_supervisor.inventory import completeness

    cfg = dict(checks=["resource-monitor"], commands=[])
    report = dict(
        inventory=dict(languages=["python"]),
        results=[dict(id="resource-monitor", status="pass")],
    )
    gaps = completeness(cfg, report)["runtime_gaps"]
    assert (
        "主进程资源峰值" not in gaps
        and "资源持续增长" in gaps
        and "故障恢复时限" in gaps
    )


@pytest.mark.parametrize("limit,status", [(1, "fail"), (3, "pass")])
def test_process_group(tmp_path, limit, status):
    """并发子进程需参与峰值且退出后 CPU 计数不得倒退。

    Args:
        tmp_path: 独立目录。
        limit: 最大进程数。
        status: 预期状态。
    """
    body = """import subprocess,sys,time
child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(0.35)'])
child.wait()
time.sleep(0.16)
"""
    row = measure(
        tmp_path, body, process_group=True, min_processes=2, limits={"processes": limit}
    )
    assert row["status"] == status, row
    samples = [
        json.loads(line) for line in Path(row["evidence"]).read_text().splitlines()
    ]
    assert {sample["processes"] for sample in samples} == {1, 2}
    assert samples[-1]["processes"] == 1
    for sample in samples:
        assert sample["cpu_percent"] >= 0
        assert len(sample["members"]) == sample["processes"]
        for metric in ("threads", "open_fds", "rss_mib"):
            assert sample[metric] == sum(member[metric] for member in sample["members"])


def test_missing_child(tmp_path):
    """计划中的并发负载缺席时不能通过。

    Args:
        tmp_path: 独立目录。
    """
    row = measure(
        tmp_path, "import time;time.sleep(0.3)", process_group=True, min_processes=2
    )
    assert row["status"] == "error" and "并发进程" in row["reason"]


def test_lingering_child(tmp_path):
    """脚本退出后仍有同组子进程应报错并触发清理。

    Args:
        tmp_path: 独立目录。
    """
    row = measure(
        tmp_path,
        "import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-c','import time;time.sleep(4)'])\ntime.sleep(0.2)",
        process_group=True,
    )
    assert row["status"] == "error" and "同组仍有" in row["reason"]


@pytest.mark.parametrize(
    "settings",
    [
        dict(process_group=1),
        dict(min_processes=1),
        dict(process_group=True, min_processes=0),
        dict(limits={"processes": 1}),
    ],
)
def test_group_policy(tmp_path, settings):
    """仅同组模式可配置进程数限制。

    Args:
        tmp_path: 独立目录。
        settings: 错误设置。
    """
    with pytest.raises(ValueError):
        measure(tmp_path, "pass", **settings)


@pytest.mark.parametrize("exits", [True, False])
def test_child_memory_disappears(monkeypatch, exits):
    """释放地址空间后延迟退出可以复核，存活子进程缺失指标仍须报错。

    Args:
        monkeypatch: 模拟进程采样。
        exits: 原进程身份是否在再次核对时消失。
    """
    from code_supervisor import resources

    snapshots = iter([[(1, 10), (2, 20)], [(2, 20)], [(2, 21)] if exits else [(2, 20)]])

    def read(pid):
        """返回主进程采样，模拟子进程已释放内存。

        Args:
            pid: 模拟进程号。
        """
        if pid == 2:
            raise KeyError("VmRSS")
        return 1, dict(rss_mib=4, threads=1, open_fds=3)

    def members(leader):
        """依次提供模拟的进程身份快照。

        Args:
            leader: 受监测的进程组长编号。
        """
        assert leader == 1
        return next(snapshots, [(2, 20)])

    monkeypatch.setattr(resources, "read_sample", read)
    monkeypatch.setattr(resources, "group_members", members)
    if exits:
        current, _, totals, _ = resources.group_sample(1, {})
        assert current == {(1, 10): 1} and totals["processes"] == 1
    else:
        with pytest.raises(resources.CheckError, match="VmRSS"):
            resources.group_sample(1, {})


@pytest.mark.parametrize(
    "count,kind,states,status",
    [
        (1, "demo/msg/State", ["inactive", "active"], "pass"),
        (0, "demo/msg/State", ["inactive", "active"], "fail"),
        (1, "other/msg/State", ["inactive", "active"], "fail"),
        (1, "demo/msg/State", ["active", "inactive"], "fail"),
        (True, "demo/msg/State", ["inactive", "active"], "error"),
        (1, "demo/msg/State", None, "error"),
    ],
)
def test_ros_evidence(tmp_path, count, kind, states, status):
    """运行验收命令，核对消息接收与节点状态证据。

    Args:
        tmp_path: 测试工程。
        count: 消息计数。
        kind: 消息类型。
        states: 实测状态。
        status: 预期结论。
    """
    data = dict(
        checks=dict(ready=True),
        ros_topics={"/state": dict(type=kind, received=count)},
        ros_states={"/node": states},
    )
    (tmp_path / "report.py").write_text(
        f"import pathlib,sys\npathlib.Path(sys.argv[1]).write_text({json.dumps(data)!r})"
    )
    settings = dict(
        acceptance=dict(
            inputs=["report.py"],
            argv=["{python}", "report.py", "{report}"],
            report="run.json",
            ros_topics={"/state": "demo/msg/State"},
            ros_states={"/node": ["inactive", "active"]},
        )
    )
    validate_settings(settings)
    row = advanced_checks(
        tmp_path,
        dict(checks=["acceptance"], settings=settings),
        {"report.py": "python"},
        tmp_path,
        "full",
        True,
    )[0]
    assert row["status"] == status, row


@pytest.mark.parametrize(
    "options",
    [
        dict(ros_topics={}),
        dict(ros_states={"node": ["active"]}),
        dict(ros_topics={"state": False}),
    ],
)
def test_bad_ros_evidence_settings(options):
    """拒绝空话题集、类型错误和无法核对顺序的轨迹。

    Args:
        options: 待验证的设置。
    """
    with pytest.raises(ValueError):
        validate_settings({"stability": options})


@pytest.mark.parametrize(
    "rate,status", [(10, "pass"), (9, "fail"), (None, "error"), (False, "error")]
)
def test_stability_minimum(tmp_path, rate, status):
    """同时核对时延上限和吞吐量下限，列出每个越界轮次。

    Args:
        tmp_path: 临时项目。
        rate: 模拟吞吐量。
        status: 预期状态。
    """
    data = dict(checks=dict(ok=True), metrics=dict(delay=3, rate=rate))
    (tmp_path / "report.py").write_text(
        f"import pathlib,sys\npathlib.Path(sys.argv[1]).write_text({json.dumps(data)!r})"
    )
    settings = dict(
        stability=dict(
            inputs=["report.py"],
            argv=["{python}", "report.py", "{report}"],
            report="run.json",
            limits={"delay": 3},
            minimums={"delay": 3, "rate": 10},
            rounds=2,
        )
    )
    validate_settings(settings)
    row = advanced_checks(
        tmp_path,
        dict(checks=["stability"], settings=settings),
        {"report.py": "python"},
        tmp_path,
        "stability",
        True,
    )[0]
    assert row["status"] == status, row
    if status != "error":
        assert row["metrics"]["rate"]["failed_rounds"] == ([1, 2] if rate == 9 else [])
        assert row["metrics"]["delay"]["failed_rounds"] == []


@pytest.mark.parametrize(
    "bounds", [{}, {"rate": True}, {"delay": 5}, {"rate": float("nan")}]
)
def test_invalid_minimums(bounds):
    """拒绝无效下限和自相矛盾的验收区间。

    Args:
        bounds: 待核对下限。
    """
    with pytest.raises(ValueError, match="minimums"):
        validate_settings(dict(acceptance=dict(limits={"delay": 3}, minimums=bounds)))


@pytest.mark.parametrize(
    "report,expected",
    [
        ('{"checks":{"ready":false,"ready":true}}', "error"),
        ('{"checks":{"ready":false},"checks":{"ready":true}}', "error"),
        ('{"checks":{"ready":true},"metrics":{"delay":99,"delay":1}}', "error"),
        ('{"checks":{"ready":true," ":true}}', "error"),
        ('{"checks":{"other":true}}', "error"),
        ('{"checks":{"ready":true},"extra":NaN}', "error"),
        ("[]", "error"),
        ('{"checks":{"ready":false}}', "fail"),
        ('{"checks":{"ready":true,"other":false}}', "fail"),
        ('{"checks":{"ready":true}}', "pass"),
    ],
)
def test_acceptance_evidence(tmp_path, report, expected):
    """项目命令不能利用重复字段覆盖失败或遗漏必需判据。

    Args:
        tmp_path: 临时工程。
        report: 命令输出的原始 JSON。
        expected: 预期门禁状态。
    """
    (tmp_path / "report.py").write_text(
        f"from pathlib import Path\nPath('run.json').write_text({report!r})"
    )
    settings = dict(
        acceptance=dict(
            inputs=["report.py"],
            argv=["{python}", "report.py"],
            report="run.json",
            required_checks=["ready"],
        )
    )
    validate_settings(settings)
    row = advanced_checks(
        tmp_path,
        dict(checks=["acceptance"], settings=settings),
        {"report.py": "python"},
        tmp_path,
        "full",
        True,
    )[0]
    assert row["status"] == expected, row


@pytest.mark.parametrize("required", [[], "ready", [" "], ["ready", "ready"], [False]])
def test_invalid_required_checks(required):
    """拒绝空白、重复或类型错误的判据名称。

    Args:
        required: 待核对的必需判据。
    """
    with pytest.raises(ValueError, match="required_checks"):
        validate_settings(dict(stability=dict(required_checks=required)))


@pytest.mark.parametrize("directory", [True, False])
def test_linked_acceptance_report(tmp_path, directory):
    """命令执行后重新核对文件及父目录，避免链接到旧证据。

    Args:
        tmp_path: 临时工程。
        directory: 是否用父目录链接替换预期目录。
    """
    (tmp_path / "report.py").write_text(
        "from pathlib import Path\nPath('old').mkdir()\n"
        """Path('old/run.json').write_text('{"checks":{"ready":true}}')\n"""
        + (
            "Path('new').symlink_to('old')"
            if directory
            else "Path('new').mkdir()\nPath('new/run.json').symlink_to('../old/run.json')"
        )
    )
    settings = dict(
        acceptance=dict(
            inputs=["report.py"], argv=["{python}", "report.py"], report="new/run.json"
        )
    )
    row = advanced_checks(
        tmp_path,
        dict(checks=["acceptance"], settings=settings),
        {"report.py": "python"},
        tmp_path,
        "full",
        True,
    )[0]
    assert row["status"] == "error" and "原路径" in row["reason"], row


def test_missing_second_round_check(tmp_path):
    """每轮单独核对必需判据，上一轮的完整证据不能代替下一轮。

    Args:
        tmp_path: 临时工程目录。
    """
    (tmp_path / "report.py").write_text("""import json
from pathlib import Path
checks = {"ready": True}
if Path.cwd().parent.name == "round-1":
    checks["reconnect"] = True
Path("report.json").write_text(json.dumps(dict(checks=checks, metrics=dict(delay=1))))
""")
    settings = dict(
        stability=dict(
            inputs=["report.py"],
            argv=["{python}", "report.py"],
            report="report.json",
            limits={"delay": 2},
            rounds=2,
            required_checks=["ready", "reconnect"],
        )
    )
    validate_settings(settings)
    row = advanced_checks(
        tmp_path,
        dict(checks=["stability"], settings=settings),
        {"report.py": "python"},
        tmp_path,
        "stability",
        True,
    )[0]
    assert row["status"] == "error" and "reconnect" in row["reason"], row
    assert "第 2 轮" in row["reason"]
    assert list(tmp_path.rglob("round-1/acceptance.json"))


@pytest.mark.parametrize("gap,status", [(50, "pass"), (51, "error")])
def test_sample_gap(tmp_path, monkeypatch, gap, status):
    """总时长足够但出现超限采样间隔时，不能当作完整观测。

    Args:
        tmp_path: 测试工程。
        monkeypatch: 模拟采样边界。
        gap: 实际最大采样间隔毫秒数。
        status: 预期状态。
    """
    from code_supervisor import resources

    def execute(*args, monitor, **kwargs):
        """模拟一段存在采样间隙的记录。

        Args:
            args: 进程参数。
            monitor: 监控器。
            kwargs: 其余运行设置。
        """
        monitor.count = 10
        monitor.duration = 1
        monitor.max_gap_ms = gap
        monitor.peaks = {"threads": 1}
        return dict(status="pass")

    monkeypatch.setattr(resources, "execute", execute)
    row = measure(tmp_path, "pass", limits={"threads": 2}, max_sample_gap_ms=50)
    assert row["status"] == status and row["max_sample_gap_ms"] == gap


@pytest.mark.parametrize(
    "events,expected",
    [
        ([(1, 2, 6), (9, 10, 12)], 5),
        ([(1, 2, 6), (9, 10, 24)], 15),
        ([(1, 2, 6)], None),
        ([(1, 2, 6), (4, 5, 8)], None),
        ([(1, 1, 1), (1, 1, 1)], None),
        ([(1, 2, 6), (7, 9, 8)], None),
    ],
)
def test_repeated_recoveries(events, expected):
    """要求连续多次恢复证据，保留最慢值和超时事件序号。

    Args:
        events: 同一场景的故障、检测和恢复时间。
        expected: 最慢耗时，空值表示证据错误。
    """
    from code_supervisor.acceptance import recovery_times
    from code_supervisor.tasks import CheckError

    records = [dict(fault_ms=a, detected_ms=b, recovered_ms=c) for a, b, c in events]
    issues = []
    args = (
        dict(recovery={"network": records}),
        {"network": 10},
        issues,
        {"network": 2},
    )
    if expected is None:
        with pytest.raises(CheckError):
            recovery_times(*args)
    else:
        assert recovery_times(*args) == {"network": expected}
        assert len(issues) == int(expected > 10)
        if issues:
            assert "第 2 次" in issues[0]["message"]


@pytest.mark.parametrize("counts", [{}, {"net": 0}, {"net": True}, {"other": 1}])
def test_invalid_recovery_counts(counts):
    """次数必须为正整数且绑定已声明时限的场景。

    Args:
        counts: 待检查次数。
    """
    with pytest.raises(ValueError, match="min_recoveries"):
        validate_settings(
            dict(acceptance=dict(recovery_ms={"net": 10}, min_recoveries=counts))
        )


def test_drift_and_thread_span(tmp_path):
    """间歇增长不满足连续增长条件，间断的线程负载不能累加。

    Args:
        tmp_path: 临时采样目录。
    """
    from code_supervisor.resources import growth_summary, thread_span

    path = tmp_path / "samples.jsonl"
    values = [2] * 3 + [1] * 3 + [3] * 3 + [5] * 2
    path.write_text(
        "".join(
            json.dumps(dict(threads=v, seconds=i)) + "\n" for i, v in enumerate(values)
        )
    )
    summary = growth_summary(path, {"threads": 1}, 3)["threads"]
    assert summary["increase"] == 0 and summary["drift"] == 3
    assert thread_span(path, 2) == 4


def test_thread_duration(tmp_path):
    """单线程命令不能作为多线程工作负载的证据。

    Args:
        tmp_path: 临时工程。
    """
    settings = dict(min_threads=2, min_thread_seconds=0.08, max_sample_gap_ms=500)
    row = measure(tmp_path, "import time;time.sleep(0.3)", **settings)
    assert row["status"] == "error" and row["thread_span_seconds"] == 0


def test_thread_drift(tmp_path):
    """实际保留新建线程，核对首尾窗口增量和负载时长。

    Args:
        tmp_path: 临时工程。
    """
    row = measure(
        tmp_path,
        """import json, time, threading
from pathlib import Path
log=Path("../resources.jsonl")
def wait_for(count, threads):
    while True:
        lines=log.read_bytes().split(b"\\n")[:-1]
        if sum(json.loads(row)["threads"] == threads for row in lines) >= count:
            return
        time.sleep(0.005)
wait_for(3,1)
threading.Thread(target=threading.Event().wait,daemon=True).start()
wait_for(9,2)
""",
        min_threads=2,
        min_thread_seconds=0.08,
        max_sample_gap_ms=500,
        drift_limits={"threads": 0},
        window_samples=3,
    )
    assert row["status"] == "fail" and row["growth"]["threads"]["drift"] == 1
    assert row["findings"][0]["rule"] == "RESOURCE-DRIFT"


@pytest.mark.parametrize(
    "received", [["a", "b"], ["a"], ["b", "a"], ["a", "b", "b"], [], ["a", "c"]]
)
def test_flow_sequence(received):
    """同一条消息经过多节点需保持次序、身份与数量。

    Args:
        received: 末端记录的标识。
    """
    from code_supervisor.acceptance import flow_issues, validate_ros

    options = dict(
        ros_flows={
            "x": dict(nodes=["tx", "bridge", "rx"], min_messages=2, min_processes=2)
        }
    )
    validate_ros(options)
    rows = [
        dict(node="tx", pid=2, messages=["a", "b"]),
        dict(node="bridge", pid=3, messages=["a", "b"]),
        dict(node="rx", pid=3, messages=received),
    ]
    issues = list(flow_issues(dict(ros_flows={"x": rows}), options))
    assert [item["rule"] for item in issues] == (
        [] if received == ["a", "b"] else ["ROS-FLOW"]
    )


@pytest.mark.parametrize(
    "fault", ["missing", "pid", "single", "duplicate", "empty", "route"]
)
def test_flow_evidence(fault):
    """证据不完整不得充当有效观测。

    Args:
        fault: 异常证据类型。
    """
    from code_supervisor.acceptance import flow_issues, validate_ros
    from code_supervisor.tasks import CheckError

    options = dict(
        ros_flows={"x": dict(nodes=["tx", "rx"], min_messages=2, min_processes=2)}
    )
    rows = [
        dict(node="tx", pid=1, messages=["a", "b"]),
        dict(node="rx", pid=2, messages=["a", "b"]),
    ]
    if fault == "missing":
        rows = []
    elif fault == "pid":
        rows[0]["pid"] = True
    elif fault == "single":
        rows[0]["pid"] = 2
    elif fault == "duplicate":
        rows[0]["messages"] = ["a", "a"]
    elif fault == "empty":
        rows[1]["messages"] = [""]
    else:
        rows.reverse()
    with pytest.raises(CheckError):
        list(flow_issues(dict(ros_flows={"x": rows}), options))
    options["ros_flows"]["x"]["min_processes"] = True
    with pytest.raises(ValueError):
        validate_ros(options)


@pytest.mark.parametrize("name", ["acceptance", "stability"])
def test_ros_flow_validation(name):
    """只配置消息流时也应在执行项目前拒绝错误的输入。

    Args:
        name: 单轮或多轮运行入口。
    """
    with pytest.raises(ValueError, match="ros_flows"):
        validate_settings({name: dict(ros_flows={})})


@pytest.mark.parametrize(
    "limit,count,status", [(50, 1, "pass"), (49, 1, "fail"), (50, 2, "error")]
)
def test_monitor_recovery(tmp_path, limit, count, status):
    """联合判定资源峰值、恢复时限和次数。

    Args:
        tmp_path: 隔离工程。
        limit: 毫秒上限。
        count: 至少需要的次数。
        status: 预期状态。
    """
    data = {
        "recovery": {"pause": {"fault_ms": 0, "detected_ms": 30, "recovered_ms": 50}}
    }
    row = measure(
        tmp_path,
        f"import time,sys,pathlib;time.sleep(0.2);pathlib.Path(sys.argv[1]).write_text({json.dumps(data)!r})",
        argv=["{python}", "measure.py", "{report}"],
        recovery_report="events.json",
        recovery_ms={"pause": limit},
        min_recoveries={"pause": count},
    )
    assert row["status"] == status, row
    if status != "error":
        assert row["recovery_ms"] == {"pause": 50}


def test_monitor_report_guard(tmp_path):
    """拒绝缺少时限、越界路径和复用输入。

    Args:
        tmp_path: 隔离工程。
    """
    with pytest.raises(ValueError):
        measure(tmp_path, "", recovery_report="events.json")
    with pytest.raises(ValueError):
        measure(
            tmp_path, "", recovery_report="../events.json", recovery_ms={"pause": 1}
        )
    assert (
        measure(
            tmp_path, "pass", recovery_report="measure.py", recovery_ms={"pause": 1}
        )["status"]
        == "error"
    )


@pytest.mark.parametrize(
    "received,expected",
    [
        (["b", "a", "a", "x", "x"], (1, 1, 2, True, 1)),
        (["a", "c"], (1, 0, 0, False, 2)),
        (["a", "b", "c", "b"], (0, 1, 0, False, 4)),
        ([], (3, 0, 0, False, 1)),
    ],
)
def test_delivery_counts(received, expected):
    """区分漏收、重复、未知和乱序，避免位置偏移导致多算。

    Args:
        received: 下游记录。
        expected: 各项诊断和首个差异位置。
    """
    from code_supervisor.acceptance import flow_issues

    options = dict(
        ros_flows={"x": dict(nodes=["tx", "rx"], min_messages=3, min_processes=2)}
    )
    rows = [
        dict(node="tx", pid=1, messages=["a", "b", "c"]),
        dict(node="rx", pid=2, messages=received),
    ]
    (issue,) = flow_issues(dict(ros_flows={"x": rows}), options)
    assert (
        tuple(
            issue["delivery"][key]
            for key in (
                "missing",
                "duplicates",
                "unexpected",
                "reordered",
                "first_mismatch",
            )
        )
        == expected
    )
