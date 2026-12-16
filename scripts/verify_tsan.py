"""在隔离目录编译正反例，验证 ThreadSanitizer 可以运行并能识别竞争。"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from code_supervisor.native import runtime_problems

SOURCE = """
#include <atomic>
#include <thread>
std::atomic<bool> ready{false};
#ifdef SYNC
std::atomic<int> value{0};
#else
int value = 0;
#endif
void work() {
    while (!ready.load()) std::this_thread::yield();
    for (int i=0; i<1000; ++i) ++value;
}
int main() {
    std::thread a(work), b(work);
    ready.store(true);
    a.join();
    b.join();
#ifdef SYNC
    if (value != 2000) return 1;
#endif
    return 0;
}
"""


def classify(mode, code, log):
    """同步对照必须干净退出，竞争对照必须给出实际数据竞争诊断。

    Args:
        mode: 同步或竞争对照名称。
        code: 程序退出码。
        log: 合并的进程输出。
    """
    problems = runtime_problems(log)
    race = "WARNING: ThreadSanitizer: data race" in log
    valid = (
        (code == 0 and "ThreadSanitizer" not in log)
        if mode == "sync"
        else (code == 66 and race)
    )
    return dict(
        mode=mode,
        returncode=code,
        problems=problems,
        race=race,
        matched=valid and not problems,
    )


def probe(compiler, rounds, directory):
    """以相同编译选项构建两种对照，逐次启动独立进程并保留全部失败。

    Args:
        compiler: 本机可信 C++ 编译器路径。
        rounds: 重复次数。
        directory: 本轮独立构建目录。
    """
    source = directory / "check.cpp"
    source.write_text(SOURCE)
    observations = []
    for mode in ("sync", "race"):
        target = directory / mode
        command = [
            compiler,
            "-std=c++17",
            "-g",
            "-O1",
            "-pthread",
            "-fsanitize=thread",
            str(source),
            "-o",
            str(target),
        ]
        if mode == "sync":
            command.append("-DSYNC")
        subprocess.run(command, check=True, timeout=60)
        for _ in range(rounds):
            result = subprocess.run(
                [str(target)],
                env=dict(os.environ, TSAN_OPTIONS="exitcode=66"),
                timeout=15,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                check=False,
            )
            row = classify(mode, result.returncode, result.stdout)
            observations.append(dict(row, log=result.stdout))
    return observations


def main():
    """输出 JSON，对照失败、编译失败或启动超时统一返回执行错误。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--compiler", default="g++")
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("至少需要一轮对照")
    try:
        with tempfile.TemporaryDirectory() as directory:
            rows = probe(args.compiler, args.rounds, Path(directory))
        passed = all(item["matched"] for item in rows)
        print(
            json.dumps(
                dict(compiler=args.compiler, passed=passed, observations=rows),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if passed else 2
    except (OSError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(passed=False, error=str(exc)), ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
