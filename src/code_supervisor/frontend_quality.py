"""JavaScript 生态质量工具适配，核对范围、报告和门槛，不把缺失证据算通过。"""

import json
import math
from pathlib import Path
import re
import shlex

from .checks import finding
from .frontend import lint_rule
from .config import inside
from .process import execute
from .tasks import CheckError, save, selected_files, snapshot


def selection(root, files, options):
    """返回检查的明确前端文件列表。

    Args:
        root: 工程根目录。
        files: 已发现的源码映射。
        options: 检查配置。
    """
    return sorted(set(selected_files(root, files, options, "javascript")))


def binary(root, package, entry):
    """取得项目本地工具入口，不通过 npx 自动下载。

    Args:
        root: 工程根目录。
        package: npm 包名。
        entry: 包内程序相对路径。
    """
    path = root / "node_modules" / package / entry
    if not path.is_file():
        raise CheckError(f"缺少本地依赖：{package}；请先安装开发依赖")
    return ["node", str(path)]


def read_json(path):
    """读取本次执行生成的 JSON，缺失或无效时传播错误。

    Args:
        path: 报告路径。
    """
    return json.loads(path.read_text(encoding="utf-8"))


def relative(root, name):
    """将报告路径归一化为工程内相对路径，拒绝越界。

    Args:
        root: 工程根目录。
        name: 工具报告的路径。
    """
    return inside(root, name).relative_to(root).as_posix()


def finish(result, issues, **extra):
    """保留执行证据并按诊断生成结果。

    Args:
        result: 外部工具结果。
        issues: 已核对的诊断列表。
        extra: 范围、度量与报告等证据字段。
    """
    return dict(result, status="fail" if issues else "pass", findings=issues, **extra)


def complexity(root, files, options, output):
    """运行 ESLint 圈复杂度、嵌套和函数规模门禁。

    Args:
        root: 工程根目录。
        files: 扫描映射。
        options: 可配置的整数门槛。
        output: 独立证据目录。
    """
    names = selection(root, files, options)
    manifest = save(output, "input", dict(root=str(root), files=names, options=options))
    report = output / "complexity.json"
    result = execute(
        ["node", str(Path(__file__).with_suffix(".mjs")), manifest, str(report)],
        root,
        output / "complexity.log",
        options.get("timeout", 120),
    )
    if result["status"] != "pass":
        return dict(result, status="error")
    records = read_json(report)
    seen, issues, errors = set(), [], []
    for record in records:
        name = record["file"]
        if name not in names or name in seen:
            raise CheckError("复杂度报告含重复或范围外文件")
        seen.add(name)
        if "error" in record:
            errors.append(dict(file=name, reason=record["error"]))
        else:
            for message in record["messages"]:
                rule = lint_rule(message, "JS-PARSE")
                if message.get("fatal") or rule == "JS-PARSE":
                    errors.append(dict(file=name, reason=message["message"]))
                issues.append(
                    finding(
                        name,
                        message.get("line") or 1,
                        rule,
                        message["message"],
                    )
                )
    if seen != set(names):
        raise CheckError("复杂度报告漏扫文件")
    return dict(
        finish(result, issues, files=names, evidence=str(report), unparsed=errors),
        status="error" if errors else "fail" if issues else "pass",
    )


def duplicates(root, files, options, output):
    """运行 jscpd 精确 token 重复检测，保留候选位置。

    Args:
        root: 工程根目录。
        files: 扫描映射。
        options: 最小行数、token 数与允许重复百分比。
        output: 独立证据目录。
    """
    names = selection(root, files, options)
    # 只按字节读取一次，避免非 UTF-8 文件在统计行数时抛出解码异常。
    sizes = {n: (root / n).read_bytes() for n in names}
    lines = {n: len(data.splitlines()) for n, data in sizes.items()}
    config = save(
        output,
        "jscpd-config",
        dict(
            minLines=options.get("min_lines", 5),
            minTokens=options.get("min_tokens", 50),
            # 已选源码必须全部扫描，不能被 jscpd 的默认体积上限排除。
            maxLines=max(1000, *(count + 1 for count in lines.values())),
            maxSize=f"{max(102400, *(len(d) + 1 for d in sizes.values()))}b",
            # jscpd 阈值：匹配百分比 >= threshold 的片段才被报告。
            # 100 表示让 jscpd 报告所有重复，由 maximum 参数决定是否通过。
            threshold=options.get("threshold", 100),
            reporters=["json"],
            output=str(output),
            gitignore=False,
            format=["javascript", "jsx", "typescript", "tsx", "vue"],
            formatOptions={"javascript": {"extensions": ["js", "mjs", "cjs"]}},
        ),
    )
    result = execute(
        [*binary(root, "jscpd", "bin/jscpd"), "--config", config, *names],
        root,
        output / "duplicates.log",
        options.get("timeout", 120),
    )
    if result["status"] != "pass":
        return dict(result, status="error")
    report = output / "jscpd-report.json"
    data = read_json(report)
    total = data["statistics"]["total"]
    percentage = total["percentage"]
    if (
        not isinstance(percentage, (int, float))
        or not math.isfinite(percentage)
        or not 0 <= percentage <= 100
    ):
        raise CheckError("重复检测统计无效或未覆盖全部文件；请核对扩展名和空文件")
    seen = {
        relative(root, n)
        for fmt in data["statistics"]["formats"].values()
        for n in fmt["sources"]
    }
    short = [n for n in names if lines[n] < options.get("min_lines", 5)]
    if seen - set(names) or set(names) - seen - set(short):
        raise CheckError("重复检测漏扫非短文件或包含范围外文件")
    issues = []
    for clone in data["duplicates"]:
        first, second = clone["firstFile"], clone["secondFile"]
        left, right = relative(root, first["name"]), relative(root, second["name"])
        if left not in names or right not in names:
            raise CheckError("重复报告出现范围外源码")
        if percentage > options.get("maximum", 5):
            issues.append(
                finding(
                    left,
                    first["start"],
                    "JS-DUPLICATE",
                    f"与 {right}:{second['start']} 重复 {clone['lines']} 行；整体重复率 {percentage}%",
                )
            )
    if percentage > options.get("maximum", 5) and not issues:
        raise CheckError("重复率超标但报告没有重复位置")
    return finish(
        result,
        issues,
        files=names,
        below_min_lines=short,
        metrics=total,
        evidence=str(report),
        scope="token 重复候选，不证明业务语义相同",
    )


def coverage(root, files, options, output):
    """执行 c8 或 Vitest 覆盖率，逐文件验证未测试源码没有被漏掉。

    Args:
        root: 工程根目录。
        files: 扫描映射。
        options: runner、测试 argv、配置和四项门槛。
        output: 独立证据目录。
    """
    names = selection(root, files, options)
    runner = options.get("runner", "c8")
    reports = output / "coverage"
    if runner == "c8":
        if any(Path(n).suffix in {".vue", ".jsx", ".tsx", ".ts"} for n in names):
            raise CheckError(
                "Vue/JSX/TS 覆盖率请使用 Vitest 及源映射，不能用 c8 直接解析源组件"
            )
        argv = options.get("argv")
        if not argv:
            raise CheckError("c8 覆盖率必须配置测试 argv")
        config = save(
            output,
            "c8-config",
            dict(
                all=True,
                include=names,
                exclude=[],
                reporter=["json-summary", "json", "text"],
                reportsDirectory=str(reports),
                tempDirectory=str(output / "v8"),
                extension=[".js", ".mjs", ".cjs"],
            ),
        )
        command = [
            *binary(root, "c8", "bin/c8.js"),
            "--config",
            config,
            "--reports-dir",
            str(reports),
            "--temp-directory",
            str(output / "v8"),
            *argv,
        ]
    else:
        command = [
            *binary(root, "vitest", "vitest.mjs"),
            "run",
            "--coverage.enabled",
            "--coverage.reporter=json-summary",
            "--coverage.reporter=json",
            "--coverage.reportsDirectory",
            str(reports),
        ]
        if options.get("config"):
            command += ["--config", str(inside(root, options["config"]))]
        command += [f"--coverage.include={name}" for name in names]
    result = execute(
        command, root, output / "coverage.log", options.get("timeout", 300)
    )
    if result["status"] != "pass":
        return dict(
            result,
            status="error",
            reason="覆盖率基线测试未成功完成，不能据此认定覆盖率合格",
        )
    report = reports / "coverage-summary.json"
    data = read_json(report)
    rows = {
        relative(root, name): value for name, value in data.items() if name != "total"
    }
    missing = set(names) - set(rows)
    if missing:
        raise CheckError(f"覆盖率报告漏掉源码：{sorted(missing)}")
    metrics, issues = {}, []
    for metric in ("lines", "branches", "functions", "statements"):
        total = covered = 0
        for name in names:
            item = rows[name][metric]
            if (
                type(item["total"]) is not int
                or type(item["covered"]) is not int
                or not 0 <= item["covered"] <= item["total"]
            ):
                raise CheckError("覆盖率计数无效")
            total += item["total"]
            covered += item["covered"]
            pct = 100 * item["covered"] / item["total"] if item["total"] else 100
            if pct < options.get(metric, 80):
                issues.append(
                    finding(
                        name,
                        1,
                        "JS-COVERAGE",
                        f"{metric} 覆盖率 {pct:.2f}% 低于 {options.get(metric, 80)}%",
                    )
                )
        metrics[metric] = dict(
            total=total, covered=covered, pct=100 * covered / total if total else 100
        )
    if not metrics["statements"]["total"]:
        raise CheckError("覆盖率报告没有可执行语句，拒绝空报告通过")
    return finish(
        result,
        issues,
        files=names,
        metrics=metrics,
        evidence=str(report),
        scope="选定文件逐文件四项门槛；未加载文件必须计入报告",
    )


def types(root, files, options, output):
    """用 tsc checkJs 或 vue-tsc 检查选定文件，不生成业务文件。

    Args:
        root: 工程根目录。
        files: 扫描映射。
        options: 可选 tsconfig 和超时。
        output: 独立证据目录。
    """
    names = selection(root, files, options)
    compiler = dict(
        allowJs=True,
        checkJs=True,
        noEmit=True,
        noCheck=False,
        strict=True,
        skipLibCheck=True,
        target="ES2022",
        module="NodeNext",
        moduleResolution="NodeNext",
        jsx="react-jsx",
        types=["node"],
    )
    config = dict(
        compilerOptions=compiler,
        files=[str(root / n) for n in names],
        include=[],
        exclude=[],
    )
    if options.get("config"):
        config["extends"] = str(inside(root, options["config"]))
        # 工程负责框架 JSX、模块解析和环境类型；仍强制实际检查 JS 且不生成输出。
        config["compilerOptions"] = dict(
            allowJs=True, checkJs=True, noEmit=True, noCheck=False
        )
    else:
        compiler["typeRoots"] = [str(root / "node_modules/@types")]
    # 派生配置所在目录也需能解析工程的默认环境类型；显式 typeRoots 仍由父配置控制。
    modules = output / "node_modules"
    if not modules.exists():
        modules.symlink_to(root / "node_modules", target_is_directory=True)
    path = save(output, "tsconfig", config)
    vue = any(n.endswith(".vue") for n in names)
    command = binary(
        root, "vue-tsc" if vue else "typescript", "bin/vue-tsc.js" if vue else "bin/tsc"
    )
    result = execute(
        [*command, "--project", path, "--pretty", "false", "--listFiles"],
        root,
        output / "types.log",
        options.get("timeout", 120),
        finding_codes=(1, 2),
    )
    text = (output / "types.log").read_text(errors="replace")
    if result["status"] == "error":
        return result
    issues = []
    for line in text.splitlines():
        match = re.match(r"(.*?)\((\d+),\d+\): error (TS\d+): (.*)", line)
        if match:
            issues.append(
                finding(relative(root, match[1]), int(match[2]), match[3], match[4])
            )
        elif re.search(r"error TS\d+:", line):
            issues.append(finding("", 1, "JS-TYPE-CONFIG", line))
    checked = {
        relative(root, line.strip())
        for line in text.splitlines()
        if line.strip().startswith(str(root) + "/") and (root / line.strip()).is_file()
    }
    if set(names) - checked:
        raise CheckError(
            f"类型检查未覆盖选定文件：{sorted(set(names)-checked)}；详见 types.log"
        )
    for name in names:
        if re.search(
            r"(?m)^\s*(?://|/\*|\*)\s*@ts-nocheck\b", (root / name).read_text()
        ):
            issues.append(
                finding(
                    name,
                    1,
                    "JS-TYPE-DISABLED",
                    "文件使用 @ts-nocheck，不能视为类型检查通过",
                )
            )
    if result["status"] == "fail" and not issues:
        raise CheckError("类型工具失败但未生成可识别的诊断")
    return finish(
        result,
        issues,
        files=names,
        scope="JS checkJs；Vue 使用 vue-tsc；未推断的 any 和第三方声明跳过不代表业务类型安全",
    )


def dependencies(root, files, options, output):
    """使用 dependency-cruiser 检查循环引用、无法解析及显式分层规则。

    Args:
        root: 工程根目录。
        files: 扫描映射。
        options: forbidden 的 from/to 正则路径规则。
        output: 独立证据目录。
    """
    names = selection(root, files, options)
    policy = None
    if options.get("architecture"):
        from .architecture import load_architecture, architecture_findings

        if set(names) != {
            f for f, language in files.items() if language == "javascript"
        }:
            raise CheckError("启用 architecture 时不得通过 files 缩小架构扫描范围")
        policy, policy_hash = load_architecture(root, options["architecture"])
    forbidden = [
        dict(name="no-circular", severity="error", from_={}, to=dict(circular=True)),
        dict(
            name="no-unresolved",
            severity="error",
            from_={},
            to=dict(couldNotResolve=True),
        ),
    ]
    for index, rule in enumerate(options.get("forbidden", [])):
        forbidden.append(
            dict(
                name=f"layer-{index}",
                severity="error",
                from_=dict(path=rule["from"]),
                to=dict(path=rule["to"]),
            )
        )
    for rule in forbidden:
        rule["from"] = rule.pop("from_")
    settings = dict(doNotFollow=dict(path="node_modules"), tsPreCompilationDeps=True)
    if options.get("config"):
        settings["tsConfig"] = dict(fileName=str(inside(root, options["config"])))
    config = save(
        output, "dependency-config", dict(forbidden=forbidden, options=settings)
    )
    report = output / "dependencies.json"
    result = execute(
        [
            *binary(root, "dependency-cruiser", "bin/dependency-cruiser.mjs"),
            "--config",
            config,
            "--output-type",
            "json",
            "--output-to",
            str(report),
            *names,
        ],
        root,
        output / "dependencies.log",
        options.get("timeout", 120),
    )
    if result["status"] == "error":
        return result
    data = read_json(report)
    seen = {
        relative(root, m["source"])
        for m in data["modules"]
        if "node_modules" not in Path(m["source"]).parts
    }
    if set(names) - seen:
        raise CheckError(f"依赖图未覆盖全部源码：{sorted(set(names)-seen)}")
    issues = [
        finding(
            v["from"],
            1,
            "JS-DEPENDENCY",
            f"{v['rule']['name']}: {v['from']} → {v['to']}",
        )
        for v in data["summary"]["violations"]
    ]
    if result["status"] == "fail" and not issues:
        raise CheckError("依赖分析退出失败但未提供诊断")
    architecture = None
    if policy is not None:
        current_policy, current_hash = load_architecture(root, options["architecture"])
        if current_hash != policy_hash:
            raise CheckError("架构规范在检查期间发生变化")
        architecture_issues, architecture = architecture_findings(
            root, names, data, policy
        )
        issues.extend(architecture_issues)
        architecture["policy_sha256"] = policy_hash
        architecture["policy"] = options["architecture"]
        architecture["evidence"] = save(output, "architecture", architecture)
    return finish(
        result,
        issues,
        files=names,
        evidence=str(report),
        architecture=architecture,
        scope="静态依赖图；运行时动态路径不能完整推断",
    )


def vulnerabilities(root, files, options, output):
    """查询 npm 锁文件依赖漏洞，不自动升级或修复依赖。

    Args:
        root: 工程根目录。
        files: 保留统一接口，漏洞范围由 package-lock 决定。
        options: 最低严重级别与超时。
        output: 独立证据目录。
    """
    lock = root / "package-lock.json"
    if not lock.is_file():
        raise CheckError("漏洞检查需要 package-lock.json，其他包管理器需另行适配")
    report = output / "npm-audit.json"
    result = execute(
        ["npm", "audit", "--json", "--package-lock-only", "--ignore-scripts"],
        root,
        report,
        options.get("timeout", 120),
    )
    if result["status"] == "error":
        return result
    try:
        data = read_json(report)
    except json.JSONDecodeError as exc:
        if re.search(r"\bgetaddrinfo (?:EAI_AGAIN|ENOTFOUND)\b", exc.doc):
            raise CheckError(
                "npm audit 无法解析 registry 域名，请检查 DNS 和网络连接，详见 npm-audit.json"
            ) from exc
        raise CheckError("npm audit 未返回有效 JSON，详见 npm-audit.json") from exc
    if (
        not isinstance(data, dict)
        or data.get("error")
        or data.get("auditReportVersion") != 2
        or not isinstance(data.get("vulnerabilities"), dict)
        or "metadata" not in data
    ):
        raise CheckError("npm audit 服务或报告异常，不能当作无漏洞")
    levels = ["info", "low", "moderate", "high", "critical"]
    minimum = levels.index(options.get("severity", "moderate"))
    issues = []
    for name, item in data["vulnerabilities"].items():
        severity = item["severity"]
        if severity not in levels:
            raise CheckError("npm audit 返回未知严重级别")
        if levels.index(severity) >= minimum:
            issues.append(
                finding(
                    "package-lock.json",
                    1,
                    "NPM-VULNERABILITY",
                    f"{name}: {severity}，受影响版本 {item['range']}",
                )
            )
    return finish(
        result,
        issues,
        evidence=str(report),
        scope="整个 package-lock（含开发依赖）；依赖清单发送到配置的 npm registry，无自动修复",
    )


def mutation(root, files, options, output):
    """在显式源码副本中运行 Stryker，并验证变异报告没有遗漏或空运行。

    Args:
        root: 工程根目录。
        files: 扫描映射。
        options: 副本输入、测试命令或 Vitest 配置、最低分数与并发。
        output: 独立证据目录。
    """
    names = selection(root, files, options)
    work = snapshot(root, output, options)
    if any(not (work / name).is_file() for name in names):
        raise CheckError("变异源码未包含在 inputs 副本中")
    (work / "node_modules").symlink_to(root / "node_modules", target_is_directory=True)
    report = output / "mutation.json"
    runner = options.get("runner", "command")
    config = dict(
        mutate=names,
        testRunner=runner,
        coverageAnalysis="off",
        reporters=["json", "clear-text"],
        jsonReporter=dict(fileName=str(report)),
        thresholds=dict(high=80, low=60, break_=None),
        concurrency=options.get("jobs", 2),
        timeoutMS=options.get("mutant_timeout", 10000),
        tempDirName=str(work / "stryker-tmp"),
        cleanTempDir=True,
        incremental=False,
    )
    config["thresholds"]["break"] = config["thresholds"].pop("break_")
    if runner == "command":
        if not options.get("argv"):
            raise CheckError("command 变异测试需要测试 argv")
        config["commandRunner"] = dict(command=shlex.join(options["argv"]))
        config["plugins"] = []
    else:
        config["plugins"] = [
            str(root / "node_modules/@stryker-mutator/vitest-runner/dist/src/index.js")
        ]
        if options.get("config"):
            config["vitest"] = dict(configFile=str(inside(work, options["config"])))
    path = save(work, "stryker.config", config)
    result = execute(
        [*binary(root, "@stryker-mutator/core", "bin/stryker.js"), "run", path],
        work,
        output / "mutation.log",
        options.get("timeout", 600),
    )
    if result["status"] != "pass":
        reason = (
            result.get("reason")
            or "Stryker 基线、执行或超时失败；不能以残缺报告计算通过"
        )
        log = output / "mutation.log"
        if log.is_file():
            with log.open("rb") as stream:
                excerpt = stream.read(65536)
            if re.search(rb"\blisten (?:EPERM|EACCES)\b", excerpt):
                reason = "Stryker 监听端口被拒绝，请核对运行环境的监听权限并重跑；详见 mutation.log"
        return dict(result, status="error", reason=reason)
    data = read_json(report)
    rows = {relative(work, name): item for name, item in data["files"].items()}
    if set(names) != set(rows):
        raise CheckError(
            f"变异报告范围与选定文件不一致：缺少 {sorted(set(names)-set(rows))}"
        )
    counts, issues = {}, []
    for name, item in rows.items():
        if item["source"] != (root / name).read_text():
            raise CheckError("变异报告源码与检查快照不一致")
        for mutant in item["mutants"]:
            status = mutant["status"]
            if status not in {
                "Killed",
                "Survived",
                "NoCoverage",
                "Timeout",
                "CompileError",
                "RuntimeError",
                "Ignored",
            }:
                raise CheckError(f"未知变异状态：{status}")
            counts[status] = counts.get(status, 0) + 1
            if status in {"Survived", "NoCoverage"}:
                issues.append(
                    finding(
                        name,
                        mutant["location"]["start"]["line"],
                        "JS-MUTATION",
                        f"{status}: {mutant['mutatorName']}",
                    )
                )
    total = sum(
        counts.get(s, 0) for s in ("Killed", "Timeout", "Survived", "NoCoverage")
    )
    if not total or counts.get("RuntimeError") or counts.get("Ignored"):
        raise CheckError(f"变异没有有效执行或含运行错误/忽略项：{counts}")
    score = 100 * (counts.get("Killed", 0) + counts.get("Timeout", 0)) / total
    return dict(
        result,
        status="fail" if score < options.get("minimum", 80) else "pass",
        findings=issues,
        files=names,
        metrics=dict(score=score, counts=counts),
        evidence=str(report),
        scope="Stryker 选定范围；Timeout 按上游计为检出，CompileError 单独记录，不代表等价变异已人工排除",
    )
