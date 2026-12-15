"""汇总本次示例运行的检查结果，并与仓库中的源码和配置逐项核对。"""

from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

from code_supervisor.config import discover, load
from code_supervisor.inventory import project_inventory
from code_supervisor.runtime_contracts import read_json, require
from code_supervisor.tasks import CheckError

DEMOS = ("python-demo", "cpp-demo", "contracts-demo", "frontend-demo")


def verify_demo(source, work, output):
    """核对同一示例的所有配置、输入快照、结果和合并后的源码清单。

    Args:
        source: 仓库中的示例目录。
        work: 本轮隔离副本所在的父目录。
        output: 本轮全部报告的父目录。
    """
    demo = source.name
    configs = [(demo, "deep", source / "supervisor.toml")]
    if demo in {"frontend-demo", "contracts-demo"}:
        configs.append(
            (demo + "-static", "full", source.parent / "frontend-static.toml")
        )
    scope = dict(source=["."], exclude=[])
    expected = discover(source, scope)
    inputs = project_inventory(source, scope, expected, output)["input_hashes"]
    covered = set()
    checks = {}
    for label, profile, config in configs:
        reports = list((output / label).glob("*/report.json"))
        require(len(reports) == 1, f"{label} 必须有唯一的本轮报告")
        data = read_json(reports[0])
        require(
            data["root"] == str(work / demo) and data["profile"] == profile,
            f"{label} 工作目录或模式不符",
        )
        require(
            data["source_unchanged"] is True
            and type(data["exit_code"]) is int
            and data["exit_code"] == 0,
            f"{label} 输入改变或运行失败",
        )
        cfg = load(source, config)
        require(
            data["config_sha256"] == hashlib.sha256(config.read_bytes()).hexdigest(),
            f"{label} 配置指纹改变",
        )
        selected = discover(source, cfg)
        require(
            data["files"] == selected
            and data["inventory"]["input_hashes"] == inputs
            and data["hashes"] == {key: inputs[key] for key in selected},
            f"{label} 源码范围或输入指纹不符",
        )
        ids = [*cfg["checks"], *(item["id"] for item in cfg["commands"])]
        results = data["results"]
        require(
            Counter(row["id"] for row in results) == Counter(ids)
            and all(row["status"] == "pass" for row in results),
            f"{label} 检查缺失、重复或未通过",
        )
        checks[label] = len(ids)
        covered.update(selected)
    missing = sorted(set(expected) - covered)
    require(not missing, f"{demo} 漏检源码：{missing}")
    return dict(checks=checks, files=sorted(covered))


def summarize(examples, work, output):
    """保留逐项目结论，任一报告不可用或证据矛盾时返回非零。

    Args:
        examples: 仓库示例根目录。
        work: 临时副本根目录。
        output: 本轮报告根目录。
    """
    results = {}
    errors = {}
    for demo in DEMOS:
        try:
            results[demo] = verify_demo(examples / demo, work, output)
        except (CheckError, ValueError, OSError, TypeError, KeyError) as exc:
            errors[demo] = str(exc)
    summary = dict(
        projects=results,
        errors=errors,
        passed_checks=sum(sum(row["checks"].values()) for row in results.values()),
        selected_files=sum(len(row["files"]) for row in results.values()),
    )
    with (output / "summary.json").open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, ensure_ascii=False, indent=2)
    print(f"示例核验通过 {len(results)}/{len(DEMOS)}，详见 {output / 'summary.json'}")
    return 2 if errors else 0


if __name__ == "__main__":
    raise SystemExit(summarize(*(Path(arg).resolve() for arg in sys.argv[1:])))
