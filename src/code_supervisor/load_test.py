"""通过独立工作副本并发运行有限次业务验收命令。"""

from concurrent.futures import ThreadPoolExecutor
import math
import time

from .checks import finding
from .process import execute
from .tasks import CheckError, argv, save, snapshot


def load_test(root, files, options, output):
    """按命令的实际退出状态与墙钟耗时判定短时并发验收。

    Args:
        root: 项目根目录。
        files: 工程源码清单。
        options: 并行度、总样本数、P95 时限与独立副本输入。
        output: 本次报告目录。
    """
    if "files" in options:
        raise CheckError("并发验收使用 inputs 指定工作副本")
    runs = options["runs"]
    workers = options["workers"]
    workspaces = []
    for index in range(workers):
        folder = output / f"worker-{index}"
        folder.mkdir()
        workspaces.append(snapshot(root, folder, options))

    def worker(index):
        """同一工作副本内串行执行，避免多个写入者共享文件。

        Args:
            index: 工作副本序号。
        """
        rows = []
        for number in range(index, runs, workers):
            command = argv(
                options, "argv", {"{sample}": str(number), "{worker}": str(index)}
            )
            start = time.monotonic()
            result = execute(
                command,
                workspaces[index],
                output / f"sample-{number}.log",
                options.get("timeout", 30),
            )
            rows.append(
                dict(
                    sample=number,
                    worker=index,
                    ms=(time.monotonic() - start) * 1000,
                    status=result["status"],
                    code=result.get("returncode"),
                    reason=result.get("reason"),
                )
            )
            if result["status"] == "error":
                break
        return rows

    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = [row for batch in pool.map(worker, range(workers)) for row in batch]
    elapsed = time.monotonic() - start
    timings = sorted(row["ms"] for row in rows)
    p95 = timings[math.ceil(len(rows) * 0.95) - 1]
    report = save(
        output,
        "samples",
        dict(
            samples=rows,
            p95_ms=p95,
            elapsed_s=elapsed,
            completed_per_second=len(rows) / elapsed,
        ),
    )
    if len(rows) != runs or any(row["status"] == "error" for row in rows):
        return dict(
            status="error",
            reason="并发验收命令异常或样本不完整，见 samples.json",
            report=report,
        )
    issues = []
    failed = [row["sample"] for row in rows if row["status"] != "pass"]
    if failed:
        issues.append(
            finding(options["inputs"][0], 1, "LOAD-FAILED", f"失败的验收样本 {failed}")
        )
    if p95 > options["p95_ms"]:
        issues.append(
            finding(
                options["inputs"][0],
                1,
                "LOAD-P95",
                f"命令 P95 {p95:.2f} ms 超过 {options['p95_ms']} ms",
            )
        )
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        report=report,
        scope=f"{workers} 个工作副本，{runs} 次命令，含进程启动的 P95 {p95:.2f} ms",
    )
