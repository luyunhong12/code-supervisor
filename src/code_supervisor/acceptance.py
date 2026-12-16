"""业务、性质测试与性能验收的结构化报告协议。"""

from collections import Counter
import math

from .checks import finding
from .config import inside
from .runtime_contracts import read_json
from .tasks import CheckError, argv, run, save, snapshot


def recovery_times(data, limits, issues, minimums=None):
    """核对本轮故障、检测、恢复事件顺序并记录超时。

    Args:
        data: 项目生成的验收证据。
        limits: 场景名和恢复时限毫秒数。
        issues: 本轮问题列表。
        minimums: 各场景每轮至少需要的恢复记录数。
    """
    durations = {}
    events = data.get("recovery", {})
    for scenario, limit in limits.items():
        event = events.get(scenario) if isinstance(events, dict) else None
        series = [event] if isinstance(event, dict) else event
        required = (minimums or {}).get(scenario, 1)
        if not isinstance(series, list) or len(series) < required:
            raise CheckError(
                f"缺少恢复场景 {scenario} 的完整记录，至少需要 {required} 次"
            )
        previous = previous_start = -1
        for index, sample in enumerate(series, 1):
            if not isinstance(sample, dict):
                raise CheckError(f"{scenario} 第 {index} 次恢复记录格式无效")
            times = [
                sample.get(key) for key in ("fault_ms", "detected_ms", "recovered_ms")
            ]
            if (
                any(type(t) not in {int, float} or not math.isfinite(t) for t in times)
                or not 0 <= times[0] <= times[1] <= times[2]
                or times[0] < previous
                or times[0] == previous_start
            ):
                raise CheckError(
                    f"{scenario} 第 {index} 次故障、检测、恢复时间无效或顺序错误"
                )
            previous, previous_start = times[2], times[0]
            elapsed = times[2] - times[0]
            durations[scenario] = max(durations.get(scenario, 0), elapsed)
            if elapsed > limit:
                issues.append(
                    finding(
                        "",
                        1,
                        "RECOVERY-TIMEOUT",
                        f"{scenario} 第 {index} 次恢复耗时 {elapsed} 毫秒超过 {limit}",
                    )
                )
    return durations


def recovery_evidence(data, options, issues):
    """先核对事件证据和总时限，再独立检查检测与恢复两个阶段。

    Args:
        data: 项目命令的本轮报告。
        options: 恢复场景与阶段时限。
        issues: 需要追加的超时诊断。
    """
    totals = recovery_times(
        data, options.get("recovery_ms", {}), issues, options.get("min_recoveries")
    )
    result = dict(recovery_ms=totals, detection_ms={}, restore_ms={})
    for name in totals:
        records = data["recovery"][name]
        samples = [records] if isinstance(records, dict) else records
        for key, start, end, label in (
            ("detection_ms", "fault_ms", "detected_ms", "检测"),
            ("restore_ms", "detected_ms", "recovered_ms", "检测后恢复"),
        ):
            limit = options.get(key, {}).get(name)
            values = [row[end] - row[start] for row in samples]
            result[key][name] = max(values)
            if limit is not None:
                for index, value in enumerate(values, 1):
                    if value > limit:
                        issues.append(
                            finding(
                                "",
                                1,
                                "RECOVERY-TIMEOUT",
                                f"{name} 第 {index} 次{label}耗时 {value} 毫秒超过 {limit}",
                            )
                        )
    return result


def plc_reconnects(data, links, issues):
    """逐链路从首次异常计时，重试不能重置断线时钟。

    Args:
        data: 由验收命令写出的本轮报告。
        links: 各链路的重连时限和最低成功次数。
        issues: 追加超时和未恢复诊断。
    """
    observed = data.get("plc_links")
    summary = {}
    for name, spec in links.items():
        rows = observed.get(name) if isinstance(observed, dict) else None
        if not isinstance(rows, list) or not rows:
            raise CheckError(f"缺少 PLC 链路 {name} 的观测")
        previous = -1
        start = None
        elapsed = []
        for row in rows:
            if not isinstance(row, dict) or row.get("state") not in (
                "ONLINE",
                "TIMEOUT",
                "DISCONNECTED",
                "BACKOFF",
            ):
                raise CheckError(f"{name} 链路状态无效")
            stamp = row.get("at_ms")
            if (
                type(stamp) not in {int, float}
                or not math.isfinite(stamp)
                or stamp < 0
                or stamp <= previous
            ):
                raise CheckError(f"{name} 链路时间戳应严格递增")
            if previous < 0 and row["state"] != "ONLINE":
                raise CheckError(f"{name} 缺少初始在线记录")
            previous = stamp
            if row["state"] != "ONLINE":
                if start is None:
                    start = stamp
            elif start is not None:
                duration = stamp - start
                elapsed.append(duration)
                if duration > spec["max_reconnect_ms"]:
                    issues.append(
                        finding(
                            "",
                            1,
                            "PLC-RECONNECT-TIMEOUT",
                            f"{name} 第 {len(elapsed)} 次重连耗时 {duration} 毫秒，超过 {spec['max_reconnect_ms']} 毫秒",
                        )
                    )
                start = None
        if start is not None:
            issues.append(
                finding(
                    "",
                    1,
                    "PLC-OFFLINE",
                    f"{name} 自 {start} 毫秒起异常，观测结束仍未恢复",
                )
            )
        elif len(elapsed) < spec["min_reconnects"]:
            raise CheckError(f"{name} 实际重连次数不足")
        summary[name] = dict(reconnect_ms=elapsed, online=start is None)
    return summary


def validate_ros(options):
    """检查项目指定的话题类型及节点状态序列。

    Args:
        options: 单次或多轮验收设置。
    """
    if "ros_flows" in options:
        flows = options["ros_flows"]
        if not isinstance(flows, dict) or not flows:
            raise ValueError("ros_flows 需要非空映射")
        for name, spec in flows.items():
            if (
                not isinstance(name, str)
                or not name.strip()
                or not isinstance(spec, dict)
                or set(spec) != {"nodes", "min_messages", "min_processes"}
                or not valid_states(spec["nodes"])
                or len(set(spec["nodes"])) != len(spec["nodes"])
                or type(spec["min_messages"]) is not int
                or spec["min_messages"] < 1
                or type(spec["min_processes"]) is not int
                or not 1 <= spec["min_processes"] <= len(spec["nodes"])
            ):
                raise ValueError("ros_flows 需要唯一有序节点以及有效的最少消息和进程数")
    if "ros_managed_nodes" in options:
        nodes = options["ros_managed_nodes"]
        if (
            not isinstance(nodes, list)
            or not nodes
            or any(not isinstance(n, str) or not n.strip() for n in nodes)
            or len(set(nodes)) != len(nodes)
        ):
            raise ValueError("ros_managed_nodes 需要唯一的非空节点名称列表")
    for field in ("ros_topics", "ros_states"):
        if field not in options:
            continue
        required = options[field]
        if not isinstance(required, dict) or not required:
            raise ValueError(f"{field} 必须是非空映射")
        for name, expected in required.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"{field} 名称不能为空")
            if field == "ros_topics":
                if not isinstance(expected, str) or not expected.strip():
                    raise ValueError("ros_topics 需要非空消息类型")
            elif not valid_states(expected):
                raise ValueError("ros_states 需要至少两个有序状态")


def valid_states(values):
    """核对有序的非空状态名列表。

    Args:
        values: 验收报告或配置提供的状态名称。
    """
    return (
        isinstance(values, list)
        and len(values) >= 2
        and all(isinstance(value, str) and value.strip() for value in values)
    )


def flow_issues(data, options):
    """按节点核对进程数量、本轮消息的身份、顺序和完整性。

    Args:
        data: 项目命令记录的逐节点观测。
        options: 预期节点顺序和样本下限。
    """
    observed = data.get("ros_flows")
    for name, spec in options.get("ros_flows", {}).items():
        hops = observed.get(name) if isinstance(observed, dict) else None
        if not isinstance(hops, list) or not hops:
            raise CheckError(f"消息流 {name} 缺少逐节点记录")
        for row in hops:
            if (
                not isinstance(row, dict)
                or type(row.get("pid")) is not int
                or row["pid"] < 1
                or not isinstance(row.get("node"), str)
                or not row["node"].strip()
                or not isinstance(row.get("messages"), list)
                or any(not isinstance(m, str) or not m.strip() for m in row["messages"])
            ):
                raise CheckError(f"消息流 {name} 的节点、进程或消息序列无效")
        if [row["node"] for row in hops] != spec["nodes"]:
            raise CheckError(f"消息流 {name} 的节点路径不完整或顺序不符")
        if len({row["pid"] for row in hops}) < spec["min_processes"]:
            raise CheckError(f"消息流 {name} 观测到的独立进程数不足")
        baseline = hops[0]["messages"]
        if len(baseline) < spec["min_messages"] or len(set(baseline)) != len(baseline):
            raise CheckError(f"消息流 {name} 发送样本不足或基准标识重复")
        positions = {token: i for i, token in enumerate(baseline)}
        for row in hops[1:]:
            actual = row["messages"]
            if actual != baseline:
                index = next(
                    (
                        i
                        for i, pair in enumerate(zip(baseline, actual))
                        if pair[0] != pair[1]
                    ),
                    min(len(baseline), len(actual)),
                )
                counts = Counter(actual)
                order = [positions[token] for token in counts if token in positions]
                missing = len(baseline) - len(order)
                duplicates = sum(
                    counts[token] - 1 for token in counts if token in positions
                )
                unexpected = sum(
                    counts[token] for token in counts if token not in positions
                )
                reordered = any(a > b for a, b in zip(order, order[1:]))
                issue = finding(
                    "",
                    1,
                    "ROS-FLOW",
                    f"{name} 的 {row['node']} 从第 {index+1} 条开始不一致，预期 {len(baseline)} 条，观测 {len(actual)} 条，缺失 {missing} 条、重复 {duplicates} 条、未知 {unexpected} 条，已知消息首次出现顺序{'异常' if reordered else '正常'}",
                )
                issue["delivery"] = dict(
                    node=row["node"],
                    sent=len(baseline),
                    received=len(actual),
                    missing=missing,
                    duplicates=duplicates,
                    unexpected=unexpected,
                    reordered=reordered,
                    first_mismatch=index + 1,
                )
                yield issue


def ros_issues(data, options):
    """对照实际接收消息计数、类型和节点状态轨迹。

    Args:
        data: 本轮项目命令提供的证据。
        options: 预期话题与节点序列。
    """
    transitions = {
        "unconfigured": {"inactive", "finalized"},
        "inactive": {"active", "unconfigured", "finalized"},
        "active": {"inactive", "finalized"},
        "finalized": set(),
    }
    for node in options.get("ros_managed_nodes", []):
        observed = data.get("ros_states")
        states = observed.get(node) if isinstance(observed, dict) else None
        if not valid_states(states):
            raise CheckError(f"节点 {node} 缺少完整的生命周期轨迹")
        if states[0] != "unconfigured" or any(
            b not in transitions.get(a, set()) for a, b in zip(states, states[1:])
        ):
            yield finding("", 1, "ROS-TRANSITION", f"{node} 非法生命周期轨迹 {states}")
    for field in ("ros_topics", "ros_states"):
        observed = data.get(field)
        for name, expected in options.get(field, {}).items():
            value = observed.get(name) if isinstance(observed, dict) else None
            if field == "ros_topics":
                if (
                    not isinstance(value, dict)
                    or not isinstance(value.get("type"), str)
                    or not value["type"].strip()
                    or type(value.get("received")) is not int
                    or value["received"] < 0
                ):
                    raise CheckError(f"话题 {name} 缺少有效的消息类型或接收计数")
                if value["type"] != expected or not value["received"]:
                    yield finding(
                        "",
                        1,
                        "ROS-TOPIC",
                        f"{name} 期望 {expected}，实际 {value['type']}，接收 {value['received']} 条",
                    )
            else:
                if not valid_states(value):
                    raise CheckError(f"节点 {name} 缺少完整的状态轨迹")
                if value != expected:
                    yield finding(
                        "", 1, "ROS-STATES", f"{name} 期望 {expected}，实际 {value}"
                    )


def acceptance(root, files, options, output):
    """在隔离副本运行项目验收，读取本轮新生成的布尔检查与数值指标。

    Args:
        root: 工程根目录。
        files: 本次源码清单，由入口记录快照。
        options: inputs、argv、report 必填；limits 和 minimums 分别指定上下限。
        output: 本次证据目录。

    Returns:
        每项检查均为布尔值且全部为真时通过；性能指标必须有限并满足门槛。

    Raises:
        CheckError: 报告为空、陈旧、类型不符或命令执行错误。
    """
    work = snapshot(root, output, options)
    path = inside(work, options["report"])
    if path.exists():
        raise CheckError("副本已含验收报告，拒绝将旧结果当作本次证据")
    command = argv(options, "argv", {"{workspace}": str(work), "{report}": str(path)})
    _, code = run(
        command,
        work,
        output,
        "acceptance",
        options.get("timeout", 300),
        accepted=(0, 1),
    )
    if path.resolve() != path or not path.is_file():
        raise CheckError("验收报告必须在本轮副本原路径生成且为普通文件")
    try:
        data = read_json(path)
    except ValueError as exc:
        raise CheckError(f"验收报告 JSON 无效：{exc}") from exc
    if not isinstance(data, dict):
        raise CheckError("验收报告必须为 JSON 对象")
    checks = data.get("checks")
    if (
        not isinstance(checks, dict)
        or not checks
        or any(not key.strip() or type(v) is not bool for key, v in checks.items())
    ):
        raise CheckError("验收 report.checks 必须是非空布尔映射")
    missing = sorted(set(options.get("required_checks", [])) - checks.keys())
    if missing:
        raise CheckError("验收报告缺少必需判据：" + "、".join(missing))
    issues = [
        finding("", 1, "ACCEPTANCE", name + " 未通过")
        for name, value in checks.items()
        if not value
    ]
    upper = options.get("limits", {})
    lower = options.get("minimums", {})
    measurements = {}
    metrics = data.get("metrics", {})
    for name in sorted(upper.keys() | lower.keys()):
        value = metrics.get(name) if isinstance(metrics, dict) else None
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise CheckError(f"验收指标缺失或非有限：{name}")
        measurements[name] = dict(
            actual=value, lower=lower.get(name), upper=upper.get(name)
        )
        if name in upper and value > upper[name]:
            issues.append(
                finding("", 1, "PERFORMANCE", f"{name}={value} 超过 {upper[name]}")
            )
        if name in lower and value < lower[name]:
            issues.append(
                finding("", 1, "PERFORMANCE", f"{name}={value} 低于 {lower[name]}")
            )
    issues.extend(ros_issues(data, options))
    issues.extend(flow_issues(data, options))
    links = plc_reconnects(data, options.get("plc_links", {}), issues)
    timing = recovery_evidence(data, options, issues)
    if code and not issues:
        raise CheckError("验收命令失败但报告声称全部通过")
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        **timing,
        plc_links=links,
        measurements=measurements,
        evidence=save(output, "acceptance", data),
        scope="项目定义的业务、性质或性能判据；不能自动推断物理模型是否真实",
    )


def stability(root, files, options, output):
    """多轮重建隔离副本，逐轮验收并记录指标的最小值与峰值。

    Args:
        root: 工程根目录。
        files: 选定源码。
        options: 验收配置与轮次。
        output: 独立证据目录。
    """
    rounds = options.get("rounds", 3)
    limits = options.get("limits")
    if not limits:
        raise CheckError("稳定性检查需要声明非空指标上限 limits")
    lower = options.get("minimums", {})
    keys = sorted(limits.keys() | lower.keys())
    issues, samples = [], []
    slowest = {key: {} for key in ("recovery_ms", "detection_ms", "restore_ms")}
    for index in range(1, rounds + 1):
        folder = output / f"round-{index}"
        folder.mkdir()
        try:
            result = acceptance(root, files, options, folder)
        except CheckError as exc:
            raise CheckError(f"第 {index} 轮验收证据错误：{exc}") from exc
        metrics = result["measurements"]
        for field, peaks in slowest.items():
            for key, elapsed in result[field].items():
                peaks[key] = max(peaks.get(key, 0), elapsed)
        samples.append({key: metrics[key]["actual"] for key in keys})
        for issue in result["findings"]:
            issues.append(dict(issue, message=f"第 {index} 轮 {issue['message']}"))
    summary = {
        key: dict(
            minimum=min(row[key] for row in samples),
            peak=max(row[key] for row in samples),
            lower=lower.get(key),
            upper=limits.get(key),
            failed_rounds=[
                index
                for index, row in enumerate(samples, 1)
                if (key in lower and row[key] < lower[key])
                or (key in limits and row[key] > limits[key])
            ],
        )
        for key in keys
    }
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        rounds=rounds,
        metrics=summary,
        **slowest,
        evidence=save(output, "stability", samples),
        scope="重复隔离验收，指标由项目命令测量；不证明单进程长期稳定性",
    )
