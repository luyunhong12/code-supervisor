"""C++ 官方文档、真实构建、静态分析、覆盖率和运行时验证。"""

import hashlib
import json
import re
import xml.etree.ElementTree as ET

from .checks import finding
from .process import junit_result
from .tasks import CheckError, run, save, selected_files, snapshot, tool


def doxygen(root, files, options, output):
    """使用官方 Doxygen 处理声明与文档，收集警告及生成的 XML。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    names = selected_files(root, files, options, "cpp")

    def quote(p):
        """为 Doxygen 配置路径添加引号。

        Args:
            p: 需要为 Doxygen 配置引用的文件路径。
        """
        return '"' + str(p).replace("\\", "/").replace('"', '\\"') + '"'

    config = output / "Doxyfile"
    warnings = output / "doxygen-warnings.log"
    config.write_text(
        "\n".join(
            [
                "PROJECT_NAME = Supervisor",
                "OUTPUT_DIRECTORY = " + quote(output / "doxygen"),
                "INPUT = " + " ".join(quote(root / n) for n in names),
                "INPUT_ENCODING = UTF-8",
                "RECURSIVE = NO",
                "QUIET = YES",
                "GENERATE_HTML = YES",
                "GENERATE_LATEX = NO",
                "GENERATE_XML = YES",
                "EXTRACT_ALL = NO",
                "EXTRACT_PRIVATE = YES",
                "EXTRACT_STATIC = YES",
                "WARNINGS = YES",
                "WARN_IF_UNDOCUMENTED = YES",
                "WARN_IF_DOC_ERROR = YES",
                "WARN_NO_PARAMDOC = YES",
                "WARN_LOGFILE = " + quote(warnings),
                "ENABLE_PREPROCESSING = YES",
                "MACRO_EXPANSION = NO",
                "HAVE_DOT = NO",
            ]
        )
        + "\n"
    )
    log, _ = run(
        [options.get("executable") or tool("doxygen"), str(config)],
        root,
        output,
        "doxygen",
        options.get("timeout", 120),
    )
    index = output / "doxygen/xml/index.xml"
    if not index.exists():
        raise CheckError(f"Doxygen 未生成 XML，查看 {log}")
    tree = ET.parse(index)
    if not tree.findall(".//compound"):
        raise CheckError("Doxygen 没有识别文档对象")
    issues = []
    for line in warnings.read_text().splitlines():
        match = re.match(r"(.+?):(\d+):\s*(?:warning|error):\s*(.*)", line)
        if match:
            issues.append(finding(match[1], int(match[2]), "DOXYGEN", match[3]))
        elif line.strip():
            issues.append(finding("", 1, "DOXYGEN", line))
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        evidence=str(index),
        scope="官方 Doxygen 文档警告；不能证明中文说明与实现一致",
    )


def compilation_directory(entry, work):
    """解析编译条目的工作目录，相对目录以隔离副本为基准。

    Args:
        entry: 编译数据库中的单个条目。
        work: 当前隔离副本的根目录。
    """
    return (work / entry.get("directory", ".")).resolve()


def compilation_path(entry, work):
    """按编译数据库条目的工作目录解析翻译单元路径。

    Args:
        entry: 含 file 和可选 directory 的编译数据库条目。
        work: 缺省工作目录，指向当前隔离副本。
    """
    return (compilation_directory(entry, work) / entry["file"]).resolve()


def colcon_build(work, source, options, output, arguments):
    """在新工作空间构建目标包和依赖，保留每个编译变体及其工作目录。

    Args:
        work: 隔离工作空间。
        source: colcon 发现包的根目录。
        options: 目标包、并发数和超时设置。
        output: 当前检查的证据目录。
        arguments: 统一的 CMake 参数。
    """
    packages = options["colcon_packages"]
    build = work / "build"
    if not source.is_dir() or build.exists() or (work / "install").exists():
        raise CheckError("colcon 源码目录无效或已有构建产物")
    command = [
        tool("colcon"),
        "build",
        "--base-paths",
        str(source),
        "--packages-up-to",
        *packages,
        "--parallel-workers",
        str(options.get("jobs", 2)),
        "--cmake-args",
        "-DBUILD_TESTING=ON",
        *arguments,
    ]
    run(command, work, output, "colcon-build", options.get("timeout", 180))
    combined = []
    for package in packages:
        database = build / package / "compile_commands.json"
        if (
            database.is_symlink()
            or not database.is_file()
            or database.resolve().parent != build / package
        ):
            raise CheckError(f"{package} 缺少本轮编译数据库")
        entries = json.loads(database.read_text())
        if not isinstance(entries, list) or not entries:
            raise CheckError(f"{package} 编译数据库为空")
        for entry in entries:
            if (
                not isinstance(entry, dict)
                or not entry.get("file")
                or not entry.get("directory")
                or not (entry.get("command") or entry.get("arguments"))
            ):
                raise CheckError(f"{package} 编译数据库条目不完整")
            directory = (database.parent / entry["directory"]).resolve()
            if not directory.is_relative_to(work) or not directory.is_dir():
                raise CheckError(f"{package} 编译工作目录无效或越界")
            combined.append(dict(entry, directory=str(directory)))
    save(output, "compile_commands", combined)
    return build


def prepare(root, options, output, flags=""):
    """在隔离副本中配置并构建 CMake 工程，不使用旧二进制。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
        flags: 额外的编译与链接参数字符串，用于覆盖率或运行时检测。
    """
    work = snapshot(root, output, options)
    packages = options.get("colcon_packages")
    source = work / options.get("cmake_source", "src" if packages else ".")
    if not source.resolve().is_relative_to(work):
        raise CheckError("cmake_source 越界")
    command = [
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
        "-DCMAKE_BUILD_TYPE=Debug",
    ]
    if flags and options.get("instrumentation_scope") == "targets":
        # 只为明确选择的 CMake 工程设置编译和链接选项，保持 Python 宿主依赖独立。
        hook = output / "sanitizer-targets.cmake"
        hook.write_text(f"add_compile_options({flags})\nadd_link_options({flags})\n")
        command.extend(
            f"-DCMAKE_PROJECT_{name}_INCLUDE={hook.resolve()}" for name in packages
        )
    elif flags:
        command += [
            "-DCMAKE_C_FLAGS=" + flags,
            "-DCMAKE_CXX_FLAGS=" + flags,
            "-DCMAKE_EXE_LINKER_FLAGS=" + flags,
            "-DCMAKE_SHARED_LINKER_FLAGS=" + flags,
        ]
    command += options.get("configure_args", [])
    if packages:
        build = colcon_build(work, source, options, output, command)
        database = output / "compile_commands.json"
    else:
        build = work / ".build"
        command = [tool("cmake"), "-S", str(source), "-B", str(build), *command]
        run(command, work, output, "configure", options.get("timeout", 180))
        build_project(work, build, options, output, "build")
        database = build / "compile_commands.json"
    if flags:
        entries = json.loads(database.read_text())
        own = [
            entry
            for entry in entries
            if compilation_path(entry, work).is_relative_to(work)
        ]
        marker = flags.split()[0]
        if not own or any(
            marker not in entry.get("command", " ".join(entry.get("arguments", [])))
            for entry in own
        ):
            raise CheckError("构建覆盖了所需插桩参数，不能证明运行了检测版本")
    return work, build


def build_project(work, build, options, output, label):
    """执行真实增量构建；变异测试另行强制清理，避免旧产物冒充结果。

    Args:
        work: 包含显式输入的隔离工程副本目录。
        build: 当前副本的 CMake 构建目录。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
        label: 日志及相关证据文件的名称前缀。
    """
    return run(
        [
            tool("cmake"),
            "--build",
            str(build),
            "--parallel",
            str(options.get("jobs", 2)),
        ],
        work,
        output,
        label,
        options.get("timeout", 180),
    )


def runtime_problems(text):
    """从运行日志识别检测器启动失败，不把竞争诊断混入环境问题。

    Args:
        text: CTest 日志或单个测试的标准输出与错误输出。
    """
    problems = {}
    if (
        "unexpected memory mapping" in text
        or "ThreadSanitizer: incompatible memory layout" in text
    ):
        problems["TSAN-MAPPING"] = (
            "地址空间映射冲突，请核对运行库与内核兼容性，并在兼容环境复测"
        )
    if re.search(
        r"lib(?:t|a|ub|l)san\.so[^\n]*cannot allocate memory in static TLS block", text
    ):
        problems["SAN-TLS"] = (
            "静态 TLS 空间不足，请核对宿主进程与动态扩展的运行库加载顺序"
        )
    if (
        "ThreadSanitizer: CHECK failed" in text
        or "ThreadSanitizer: failed to mmap" in text
    ):
        problems["TSAN-INIT"] = (
            "线程检测器初始化或内部断言失败，需核对编译器与运行库版本"
        )
    if "FATAL: ThreadSanitizer:" in text and not any(
        key.startswith("TSAN-") for key in problems
    ):
        problems["TSAN-FATAL"] = "线程检测器异常终止，请核对原始日志"
    if (
        "AddressSanitizer: CHECK failed" in text
        or "AddressSanitizer: failed to intercept" in text
    ):
        problems["ASAN-INIT"] = (
            "地址检测运行库拦截器或内部断言失败，请核对宿主和插件的运行库"
        )
    if "ASan runtime does not come first" in text:
        problems["ASAN-ORDER"] = "地址检测运行库加载顺序错误"
    if "LeakSanitizer has encountered a fatal error" in text:
        problems["LSAN-FATAL"] = "泄漏检测器异常终止"
    return problems


def leak_records(text):
    """按进程拆分泄漏日志，提取分配栈线索，不将宿主栈等同于业务缺陷。

    Args:
        text: 测试输出的完整日志。
    """
    records = []
    for section in re.split(r"(?===\d+==ERROR: LeakSanitizer:)", text):
        match = re.match(r"==(\d+)==ERROR: LeakSanitizer:", section)
        if not match:
            continue
        stack = section.split("SUMMARY:", 1)[0]
        allocations = [
            dict(kind=kind.lower(), bytes=int(size), objects=int(count))
            for kind, size, count in re.findall(
                r"(Direct|Indirect) leak of (\d+) byte\(s\) in (\d+) object", stack
            )
        ]
        summary = re.search(
            r"SUMMARY: (?:Address|Leak)Sanitizer: (\d+) byte\(s\) leaked in (\d+) allocation",
            section,
        )
        totals = (
            dict(bytes=int(summary[1]), objects=int(summary[2])) if summary else None
        )
        detailed = (
            {
                key: sum(item[key] for item in allocations)
                for key in ("bytes", "objects")
            }
            if allocations
            else None
        )
        frames = re.findall(r"^\s*#1\s+([^\n]+)", stack, re.MULTILINE)
        records.append(
            dict(
                pid=int(match[1]),
                **(totals or detailed or dict(bytes=None, objects=None)),
                allocations=allocations,
                summary=totals,
                details_match_summary=(detailed == totals if totals else None),
                frames=frames,
            )
        )
    return records


def verify_runtime(output, label, text, junit):
    """保存测试日志与各用例中的环境错误，失败时给出复查入口。

    Args:
        output: 隔离报告目录。
        label: 本轮测试标识。
        text: 本次运行器日志。
        junit: 本次 CTest 生成的测试明细。
    """
    import platform

    problems = runtime_problems(text)
    cases = []
    leaks = []
    for case in ET.parse(junit).iter("testcase"):
        content = "\n".join(case.itertext())
        found = runtime_problems(content)
        leaks.extend(
            dict(row, case=case.get("name", "?")) for row in leak_records(content)
        )
        if found:
            cases.append(dict(name=case.get("name", "?"), codes=sorted(found)))
            problems.update(found)
    seen = {row["pid"] for row in leaks}
    leaks.extend(row for row in leak_records(text) if row["pid"] not in seen)
    if leaks:
        save(output, label + "-leaks", leaks)
    if problems:
        path = save(
            output,
            label + "-runtime",
            dict(
                problems=problems,
                cases=cases,
                system=platform.system(),
                kernel=platform.release(),
                machine=platform.machine(),
            ),
        )
        details = "，".join(f"{key} {value}" for key, value in problems.items())
        raise CheckError(f"{label} 检测运行环境异常，{details}。证据 {path}")


def test_project(work, build, options, output, label, accept_failure=False):
    """运行 CTest 并验证非空 JUnit，返回通过或发现失败。

    无测试、测试未执行、进程异常、Sanitizer运行库失败都不算成功证据。

    Args:
        work: 包含显式输入的隔离工程副本目录。
        build: 当前副本的 CMake 构建目录。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
        label: 日志及相关证据文件的名称前缀。
        accept_failure: 是否接受 CTest 退出码 8 并将测试失败交给上层分类。
    """
    packages = options.get("colcon_packages")
    if packages:
        single = dict(options)
        del single["colcon_packages"]
        setup = work / "install/local_setup.bash"
        if not setup.is_file() or setup.resolve() != setup:
            raise CheckError("未找到本轮 colcon 工作区的真实 install/local_setup.bash")
        single["_colcon_setup"] = str(setup)
        summary = {}
        for package in packages:
            code, log, count = test_project(
                work, build / package, single, output, f"{label}-{package}", True
            )
            summary[package] = dict(returncode=code, tests=count, log=str(log))
        evidence = save(output, label, summary)
        code = max(item["returncode"] for item in summary.values())
        if code and not accept_failure:
            raise CheckError(f"包测试失败，详见 {evidence}")
        return (
            code,
            output / (label + ".json"),
            sum(item["tests"] for item in summary.values()),
        )
    junit = output / (label + ".xml")
    if junit.exists() or junit.is_symlink():
        raise CheckError(f"拒绝复用已有 CTest 报告：{junit}")
    prefix = []
    if "_colcon_setup" in options:
        prefix = [
            tool("bash"),
            "--noprofile",
            "--norc",
            "-c",
            'unset COLCON_CURRENT_PREFIX; source "$1" && shift && exec "$@"',
            "supervisor-ctest",
            options["_colcon_setup"],
        ]
    log, code = run(
        [
            *prefix,
            tool("ctest"),
            "--test-dir",
            str(build),
            "--output-on-failure",
            "--no-tests=error",
            "--output-junit",
            str(junit),
        ],
        work,
        output,
        label,
        options.get("timeout", 180),
        accepted=(0, 8) if accept_failure else (0,),
    )
    result = dict(status="fail" if code else "pass")
    junit_result(junit, result)
    if result["status"] == "error":
        raise CheckError(f"CTest {result['reason']}")
    if code:
        for failure in ET.parse(junit).iter("failure"):
            if failure.get("message", "").strip().lower() == "timeout":
                raise CheckError(f"CTest 用例超时，不能判为测试检出问题：{junit}")
    text = log.read_text(errors="replace")
    verify_runtime(output, label, text, junit)
    return code, log, result["tests"]


def cpp_build(root, files, options, output):
    """在新副本构建并运行非空 C++ 测试套件。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    work, build = prepare(root, options, output)
    code, log, count = test_project(work, build, options, output, "ctest", True)
    return dict(
        status="pass" if code == 0 else "fail",
        findings=[],
        tests=count,
        evidence=str(log),
        scope=(
            "colcon 隔离构建和逐包 CTest"
            if options.get("colcon_packages")
            else "隔离 CMake 构建＋CTest；范围由 inputs/cmake_source 配置决定"
        ),
    )


def tidy_policy(options, output):
    """保留统一检查组，按需验证附加规则在本机可用。

    Args:
        options: 当前项目的检查设置。
        output: 规则证据目录。
    """
    extra = options.get("extra_checks", [])
    checks = "--checks=" + ",".join(
        ["-*", "clang-analyzer-*", "bugprone-*", "performance-*", *extra]
    )
    if extra:
        log, _ = run(
            [tool("clang-tidy"), checks, "--list-checks"],
            output,
            output,
            "tidy-rules",
            options.get("timeout", 180),
        )
        enabled = {line.strip() for line in log.read_text().splitlines()}
        missing = sorted(set(extra) - enabled)
        if missing:
            raise CheckError(f"本机 clang-tidy 没有启用指定规则 {missing}")
    return checks


def clang_tidy(root, files, options, output):
    """使用本次真实构建的编译数据库逐个分析自有翻译单元。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    checks = tidy_policy(options, output)
    names = selected_files(root, files, options, "cpp")
    work, build = prepare(root, options, output)
    selected = {(work / name).resolve(): name for name in names}
    if any(not path.is_file() for path in selected):
        raise CheckError("inputs 没有包含全部选定 C++ 文件")
    headers = {p for p in selected if p.suffix in {".h", ".hh", ".hpp", ".hxx"}}
    database = (
        output if options.get("colcon_packages") else build
    ) / "compile_commands.json"
    entries = json.loads(database.read_text())
    own = {compilation_path(e, work) for e in entries}
    own = {path for path in own if path.is_relative_to(work)}
    if set(selected) - headers - own:
        raise CheckError("编译数据库不含全部选定源文件")
    # 头文件须通过翻译单元分析；最终诊断仍严格限制在选定文件内。
    units = sorted(own if headers else own & selected.keys())
    if not units:
        raise CheckError("编译数据库不含可分析的自有翻译单元")
    seen_headers = set()
    issues = []
    commands = [entry for entry in entries if compilation_path(entry, work) in units]
    for index, entry in enumerate(commands):
        path = compilation_path(entry, work)
        directory = compilation_directory(entry, work)
        # 同一文件可能在多个目录用不同宏编译；逐条运行，避免混淆相对诊断路径。
        database_dir = output / f"tidy-db-{index}"
        database_dir.mkdir()
        (database_dir / "compile_commands.json").write_text(
            json.dumps([dict(entry, file=str(path), directory=str(directory))])
        )
        log, code = run(
            [
                tool("clang-tidy"),
                str(path),
                "-p",
                str(database_dir),
                checks,
                "--warnings-as-errors=*",
                # 先采集头文件诊断，再按解析后的精确路径过滤，兼容相对 -I 路径。
                "--header-filter=.*",
                "--extra-arg=-H",
            ],
            directory,
            output,
            f"tidy-{index}",
            options.get("timeout", 180),
            accepted=(0, 1),
        )
        text = log.read_text(errors="replace")
        if "clang-diagnostic-error" in text:
            raise CheckError(f"Clang 无法解析真实构建配置：{log}")
        seen_headers.update(
            (directory / name).resolve()
            for name in re.findall(r"^\.+ (.+)$", text, re.M)
        )
        matches = list(
            re.finditer(r"^(.+?):(\d+):\d+: (?:warning|error): (.+)$", text, re.M)
        )
        if code and not matches:
            raise CheckError(f"clang-tidy失败且无可解析诊断：{log}")
        for match in matches:
            location = (directory / match[1]).resolve()
            if location in selected:
                issues.append(
                    finding(selected[location], int(match[2]), "CLANG-TIDY", match[3])
                )
    if headers - seen_headers:
        raise CheckError("选定头文件未被本轮翻译单元包含，不能证明已分析")
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        translation_units=[str(path.relative_to(work)) for path in units],
        analyzed_commands=len(commands),
        checks_argument=checks,
        scope="仅报告选定文件；头文件通过自有翻译单元分析并验证包含记录",
    )


def merge_instances(lines):
    """按物理行合并带同一源码摘要的不同模板实例，保留所有分支计数。

    Args:
        lines: 单文件的原始 gcovr 行数据。
    """
    grouped = {}
    result = []
    for item in lines:
        number = item.get("line_number")
        if type(number) is not int:
            result.append(item)
            continue
        if number not in grouped:
            grouped[number] = []
        grouped[number].append(item)
    for group in grouped.values():
        first = group[0]
        if len(group) == 1:
            result.append(first)
            continue
        names = set()
        for item in group:
            name = item.get("function_name")
            digest = item.get("gcovr/md5")
            if (
                not isinstance(name, str)
                or not name.strip()
                or name in names
                or not isinstance(digest, str)
                or not digest
                or digest != first.get("gcovr/md5")
                or item.get("gcovr/noncode", False) != first.get("gcovr/noncode", False)
                or type(item.get("count")) is not int
                or item["count"] < 0
            ):
                raise CheckError("gcovr 行号重复，缺少唯一函数名或一致的行证据")
            names.add(name)
        result.append(
            dict(
                first,
                count=sum(item["count"] for item in group),
                branches=[b for item in group for b in item.get("branches", [])],
            )
        )
    return result


def line_coverage(rows):
    """按可执行行数计算覆盖率，拒绝零分母。

    Args:
        rows: 已按检查范围过滤的 gcovr 文件记录。
    """
    covered = total = 0
    files = set()
    for row in rows:
        if row["file"] in files:
            raise CheckError("gcovr 文件重复，须先合并进程覆盖数据")
        files.add(row["file"])
        seen = set()
        for line in row["lines"]:
            number = line.get("line_number")
            if number is not None:
                if type(number) is not int or number < 1 or number in seen:
                    raise CheckError("gcovr 行号无效或重复")
                seen.add(number)
            hits = line.get("count", 0)
            counts = [
                hits,
                *(b.get("count") for b in line.get("branches", [])),
            ]
            if any(type(count) is not int or count < 0 for count in counts):
                raise CheckError("gcovr 行或分支计数缺失或无效")
            if not line.get("gcovr/noncode", False):
                total += 1
                covered += hits > 0
    if not total:
        raise CheckError("覆盖率可执行行数为0")
    return 100 * covered / total


def package_coverage(work, rows, packages):
    """按最近的包清单归属选定源码，每个目标包都要有覆盖证据。

    Args:
        work: 隔离工作空间。
        rows: 已选定的源码覆盖记录。
        packages: 要求提供覆盖数据的包名列表。
    """
    groups = {name: [] for name in packages}
    for row in rows:
        path = (work / row["file"]).resolve()
        for parent in path.parents:
            if not parent.is_relative_to(work):
                raise CheckError(f"找不到 {row['file']} 的包清单")
            manifest = parent / "package.xml"
            if manifest.is_file() and not manifest.is_symlink():
                name = ET.parse(manifest).findtext("name", "").strip()
                if name not in groups:
                    raise CheckError(f"{row['file']} 不属于目标包")
                groups[name].append(row)
                break
        else:
            raise CheckError(f"找不到 {row['file']} 的包清单")
    rates = {}
    for name, group in groups.items():
        if not group:
            raise CheckError(f"{name} 缺少选定源码覆盖记录")
        rates[name] = line_coverage(group)
    return rates


def cpp_coverage(root, files, options, output):
    """重新插桩构建和测试，以 gcovr 采集本轮 C++ 行覆盖率。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    work, build = prepare(root, options, output, "--coverage -O0 -g")
    _, _, test_count = test_project(work, build, options, output, "coverage-tests")
    path = output / "gcovr.json"
    run(
        [tool("gcovr"), "--root", str(work), "--json", str(path), str(build)],
        work,
        output,
        "gcovr",
        options.get("timeout", 180),
    )
    data = json.loads(path.read_text())
    names = selected_files(root, files, options, "cpp")
    rows = [row for row in data.get("files", []) if row["file"] in names]
    if set(names) - {row["file"] for row in rows}:
        raise CheckError("选定 C++ 文件缺少覆盖数据，请核对构建和 files 范围")
    for row in rows:
        row["lines"] = merge_instances(row["lines"])
    rate = line_coverage(rows)
    plan = branch_plan(rows)
    from .trends import coverage_page

    packages = options.get("colcon_packages", [])
    per_package = package_coverage(work, rows, packages) if packages else {}
    threshold = options.get("minimum", 80)
    issues = (
        []
        if rate >= threshold
        else [finding("", 1, "CPP-COVERAGE", f"行覆盖率 {rate:.2f}% < {threshold}%")]
    )
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        tests=test_count,
        coverage=rate,
        package_coverage=per_package,
        coverage_details=coverage_details(rows),
        branch_plan=save(output, "branch-plan", plan),
        branch_examples=plan[:5],
        coverage_page=coverage_page(rows, output),
        evidence=str(path),
        scope="GCC/gcovr 本次插桩运行，覆盖率不是正确率",
    )


def trace_site(trace, files):
    """从日志栈中定位第一处明确属于所选源码的行。

    Args:
        trace: 检测器输出的一段栈或诊断。
        files: 工程内已选源码路径。
    """
    for line in trace.splitlines():
        for match in re.finditer(r":([1-9]\d{0,8})(?::\d+)?(?=\s|:|$)", line):
            prefix = line[: match.start()]
            candidates = [
                name
                for name in files
                if prefix == name or prefix.endswith(("/" + name, " " + name))
            ]
            if candidates:
                return dict(file=max(candidates, key=len), line=int(match[1]))
    return {}


def race_accesses(block, files):
    """提取同一次竞争中每次访问的类型、执行线程和首个项目栈帧。

    Args:
        block: 单次线程告警，不含下一条告警。
        files: 选中源码路径。
    """
    for part in re.split(
        r"\n(?=[ \t]*(?:Previous |Atomic |Read |Write ))", block, flags=re.I
    ):
        match = re.search(
            r"^\s*(Previous )?(Atomic )?(Read|Write) of size (\d{1,9}) at \S+ by (main thread|thread T\d+)[^:\n]*:",
            part,
            re.M | re.I,
        )
        if match:
            trace = part[match.end() :]
            frames = []
            for line in trace.strip().splitlines():
                if not line.strip().startswith("#"):
                    break
                frames.append(line)
            yield dict(
                previous=bool(match[1]),
                atomic=bool(match[2]),
                access=match[3].lower(),
                size=int(match[4]),
                thread=match[5],
                **trace_site("\n".join(frames), files),
            )


def lock_inversion(block, files):
    """保留检测器给出的闭环和获取点，锁顺序反转仅表示潜在死锁。

    Args:
        block: 一条 TSan 锁顺序告警。
        files: 选中的工程源码。
    """
    cycle = []
    graph = re.search(r"Cycle in lock order graph: ([^\n]+)", block)
    if graph:
        nodes = [token.strip().split(" ", 1)[0] for token in graph[1].split("=>")]
        if (
            len(nodes) > 2
            and nodes[0] == nodes[-1]
            and all(re.fullmatch(r"M\d+", node) for node in nodes)
        ):
            cycle = nodes
    edges = []
    for match in re.finditer(
        r"Mutex (M\d+) acquired here while holding mutex (M\d+)[^\n]*((?:\n[ \t]+#[^\n]*)*)",
        block,
    ):
        edges.append(
            dict(held=match[2], acquired=match[1], **trace_site(match[3], files))
        )
    site = next(
        (
            dict(file=edge["file"], line=edge["line"])
            for edge in edges
            if "file" in edge
        ),
        {},
    )
    return dict(kind="lock-order-inversion", cycle=cycle, acquisitions=edges, **site)


def sanitizer_events(rule, text, files):
    """提取明确的运行时诊断，保留无法定位的事件。

    Args:
        rule: 检测器规则名。
        text: 单个用例的输出。
        files: 当前选择的源码路径。
    """
    if rule == "TSAN":
        for block in re.split(r"(?:WARNING|ERROR): ThreadSanitizer: ", text)[1:]:
            if block.startswith("lock-order-inversion"):
                yield lock_inversion(block, files)
            elif block.startswith("data race"):
                accesses = list(race_accesses(block, files))
                site = next(
                    (
                        dict(file=item["file"], line=item["line"])
                        for item in accesses
                        if "file" in item
                    ),
                    {},
                )
                yield dict(kind="data-race", accesses=accesses, **site)
    if rule == "UBSAN":
        for line in text.splitlines():
            if re.search(r":\d+: runtime error: .*?\bnull pointer\b", line):
                yield dict(kind="null-pointer", **trace_site(line, files))
    if rule == "ASAN":
        for block in re.split(r"ERROR: AddressSanitizer: ", text)[1:]:
            kind = block.partition(" ")[0].split("\n")[0]
            if kind not in {
                "heap-use-after-free",
                "stack-use-after-return",
                "stack-use-after-scope",
                "use-after-poison",
                "double-free",
            }:
                if not block.startswith("attempting double-free"):
                    continue
                kind = "double-free"
            access, _, rest = block.partition("freed by thread")
            release, _, allocation = rest.partition("previously allocated by thread")
            event = dict(kind=kind, **trace_site(access, files))
            for key, trace in (("released_at", release), ("allocated_at", allocation)):
                if site := trace_site(trace, files):
                    event[key] = site
            yield event


def sanitizer_issues(output, packages, files=()):
    """扫描逐包 JUnit，包括父进程成功退出时 CTest 隐藏的子进程输出。

    Args:
        output: 本轮隔离测试的证据目录。
        packages: 指定的 colcon 包名，空列表表示单个 CMake 工程。
        files: 已选择的源码路径，供栈定位使用。
    """
    patterns = {
        "TSAN": r"(?:WARNING|SUMMARY|ERROR): ThreadSanitizer:|ThreadSanitizer: reported [1-9][0-9]* warnings?",
        "ASAN": r"(?:ERROR|SUMMARY): AddressSanitizer:|AddressSanitizer:DEADLYSIGNAL",
        "LSAN": r"(?:ERROR|SUMMARY): LeakSanitizer:",
        "UBSAN": r"(?:^.*:\d+(?::\d+)?: runtime error:|SUMMARY: UndefinedBehaviorSanitizer:)",
    }
    for package in packages or [""]:
        label = "sanitizer-tests" + (f"-{package}" if package else "")
        tree = ET.parse(output / (label + ".xml"))
        for case in tree.findall(".//testcase"):
            name = case.get("name", "?")
            text = "\n".join(case.itertext())
            if problems := runtime_problems(text):
                raise CheckError(
                    f"{label} / {name} 的运行环境异常 {', '.join(problems)}"
                )
            for failure in case.findall("failure"):
                reason = failure.get("message", "").strip()
                crash = {
                    "segfault": "段错误",
                    "subprocess aborted": "子进程异常中止",
                    "numerical": "算术异常",
                    "illegal": "非法指令",
                    "subprocess terminated": "子进程被终止",
                    "bus error": "总线错误",
                }.get(reason.lower())
                if crash:
                    yield finding(
                        "",
                        1,
                        "CTEST-ABNORMAL",
                        f"{label}.xml 的测试 {name} 出现{crash}（{reason}），请核对用例日志",
                    )
            for rule, pattern in patterns.items():
                if re.search(pattern, text, re.MULTILINE):
                    events = list(sanitizer_events(rule, text, files))
                    site = events[0] if events else {}
                    kinds = "、".join(dict.fromkeys(event["kind"] for event in events))
                    issue = finding(
                        site.get("file", ""),
                        site.get("line", 1),
                        rule,
                        f"{label}.xml 的测试 {name} 报告 {rule} {kinds} 诊断，请核对运行时日志",
                    )
                    if events:
                        issue["events"] = events
                    yield issue


def sanitizer_manifest(work, database, names, kind, output):
    """将显式要求的翻译单元与本轮编译命令逐个核对，保留每个编译变体。

    Args:
        work: 真实构建所在工作区。
        database: 本轮编译数据库。
        names: 要求插桩的实现文件。
        kind: 检测器名称列表。
        output: 本轮证据目录。
    """
    import shlex

    variants = {name: 0 for name in names}
    for entry in json.loads(database.read_text()):
        path = compilation_path(entry, work)
        if not path.is_relative_to(work):
            continue
        name = path.relative_to(work).as_posix()
        if name not in variants:
            continue
        flags = entry.get("arguments") or shlex.split(entry["command"])
        enabled = set()
        for flag in flags:
            if flag.startswith("-fsanitize="):
                enabled.update(flag.partition("=")[2].split(","))
            elif flag.startswith("-fno-sanitize="):
                removed = flag.partition("=")[2].split(",")
                if "all" in removed:
                    enabled.clear()
                enabled.difference_update(removed)
        if not set(kind.split(",")) <= enabled:
            raise CheckError(f"{name} 有未启用所需检测器的编译变体")
        variants[name] += 1
    save(output, "instrumented", dict(kind=kind, variants=variants))
    missing = sorted(name for name, count in variants.items() if not count)
    if missing:
        raise CheckError(f"以下文件没有独立插桩编译证据：{missing}")
    return variants


def sanitizers(root, files, options, output):
    """分别构建地址/未定义行为或线程检查版本，并运行实际测试。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    kind = options.get("kind", "address,undefined")
    if kind not in {"address,undefined", "thread"}:
        raise CheckError(
            "kind 只允许 address,undefined 或 thread，不能合并 ASan 和 TSan"
        )
    work, build = prepare(
        root,
        options,
        output,
        f"-fsanitize={kind} -fno-sanitize-recover=all -fno-omit-frame-pointer -g",
    )
    variants = {}
    if "files" in options:
        database = (
            output if options.get("colcon_packages") else build
        ) / "compile_commands.json"
        variants = sanitizer_manifest(
            work, database, selected_files(root, files, options, "cpp"), kind, output
        )
    code, log, count = test_project(
        work, build, options, output, "sanitizer-tests", True
    )
    issues = list(sanitizer_issues(output, options.get("colcon_packages", []), files))
    if code and not issues:
        issues.append(finding("", 1, "SANITIZER", "运行时检查或测试失败，请查看日志"))
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        tests=count,
        evidence=str(log),
        instrumented_variants=variants,
        scope=(
            "仅对声明的目标包插桩，依赖包未要求插桩；"
            if options.get("instrumentation_scope") == "targets"
            else ""
        )
        + f"实际执行的 {kind} 测试路径；未执行时序不作保证",
    )


def cpp_complexity(root, files, options, output):
    """使用 Lizard 计算 C++ 函数复杂度，不伪造缺少覆盖率的 CRAP。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    import lizard

    rows = []
    for name in selected_files(root, files, options, "cpp"):
        info = lizard.analyze_file(str(root / name))
        for function in info.function_list:
            rows.append(
                dict(
                    file=name,
                    line=function.start_line,
                    name=function.long_name,
                    complexity=function.cyclomatic_complexity,
                )
            )
    if not rows:
        raise CheckError("Lizard 未识别 C++ 函数")
    issues = [
        finding(
            r["file"], r["line"], "CPP-COMPLEXITY", f'{r["name"]}: CC={r["complexity"]}'
        )
        for r in rows
        if r["complexity"] >= options.get("threshold", 10)
    ]
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        evidence=save(output, "complexity", rows),
        scope="独立复杂度指标；未与覆盖率可靠匹配时不计算 CRAP",
    )


def cpp_duplicates(root, files, options, output):
    """使用固定 jscpd 的 JSON 克隆记录判定 C++ 重复候选。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    names = selected_files(root, files, options, "cpp")
    command = [
        tool("jscpd"),
        "--format",
        "cpp",
        "--reporters",
        "json",
        "--output",
        str(output),
        "--min-lines",
        str(options.get("min_lines", 5)),
        "--min-tokens",
        str(options.get("min_tokens", 50)),
        *[str(root / n) for n in names],
    ]
    run(command, root, output, "jscpd", options.get("timeout", 120))
    path = output / "jscpd-report.json"
    data = json.loads(path.read_text())
    total = data["statistics"]["total"]
    if total.get("sources", 0) == 0:
        raise CheckError("jscpd 没有扫描任何文件")
    issues = [
        finding(
            d["firstFile"]["name"],
            d["firstFile"]["start"],
            "CPP-DUPLICATE",
            f'与 {d["secondFile"]["name"]}:{d["secondFile"]["start"]} 存在克隆候选',
        )
        for d in data["duplicates"]
    ]
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        evidence=str(path),
        scope="jscpd token 克隆检测，非 dryer 相似度；阈值以下重复可能被省略",
    )


def mutation_sites(source, extended=False):
    """提取函数体中的 C++ 运算符及可选布尔常量。

    Args:
        source: 待解析的 C++ UTF-8 源码字节。
        extended: 是否增加闭区间边界和布尔常量。
    """
    from tree_sitter import Language, Parser
    import tree_sitter_cpp
    from .cpp import nodes

    tree = Parser(Language(tree_sitter_cpp.language())).parse(source)
    if tree.root_node.has_error:
        raise CheckError("C++ 变异输入无法完整解析；不猜测宏展开结构")
    replacements = {
        "+": "-",
        "-": "+",
        "*": "/",
        "/": "*",
        "<": "<=",
        ">": ">=",
        "==": "!=",
        "!=": "==",
        "&&": "||",
        "||": "&&",
    }
    if extended:
        replacements.update({"<=": "<", ">=": ">", "true": "false", "false": "true"})
    found = []
    for node in nodes(tree.root_node):
        literal = extended and node.type in {"true", "false"}
        if not literal and node.type != "binary_expression":
            continue
        parent = node.parent
        while parent and parent.type != "function_definition":
            parent = parent.parent
        if parent is None:
            continue
        if literal and not (
            parent.child_by_field_name("body")
            and parent.child_by_field_name("body").start_byte <= node.start_byte
        ):
            continue
        for child in ([node] if literal else node.children):
            text = child.text.decode()
            if (literal or not child.is_named) and text in replacements:
                found.append(
                    dict(
                        start=child.start_byte,
                        end=child.end_byte,
                        line=child.start_point.row + 1,
                        original=text,
                        replacement=replacements[text],
                    )
                )
    return found


def cpp_mutation(root, files, options, output):
    """逐个修改隔离 C++ 源码、强制重新构建并执行测试。

    这是有限二元算子变异后端，不冒充 Mull。编译无效、执行错误和预算未完成单列。
    仅测试失败算杀死；无已执行有效变异不能通过。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    names = selected_files(root, files, options, "cpp")
    work, build = prepare(root, options, output)
    _, _, baseline_count = test_project(work, build, options, output, "baseline")
    records = []
    executed = attempted = 0
    for name in names:
        path = work / name
        if not path.is_file():
            raise CheckError(f"inputs 没有包含 {name}")
        original = path.read_bytes()
        digest = hashlib.sha256(original).hexdigest()
        for site in mutation_sites(original, options.get("extended", False)):
            identity = json.dumps([name, digest, site], sort_keys=True).encode()
            record = dict(
                site, file=name, mutation_id=hashlib.sha256(identity).hexdigest()
            )
            if attempted >= options.get("max_mutants", 30):
                record["outcome"] = "budget-exhausted"
            else:
                attempted += 1
                path.write_bytes(
                    original[: site["start"]]
                    + site["replacement"].encode()
                    + original[site["end"] :]
                )
                try:
                    current, directory = work, build
                    if options.get("colcon_packages"):
                        folder = output / f"mutant-build-{len(records)}"
                        folder.mkdir()
                        current, directory = prepare(work, options, folder)
                        code = 0
                    else:
                        log, code = run(
                            [
                                tool("cmake"),
                                "--build",
                                str(build),
                                "--clean-first",
                                "--parallel",
                                "2",
                            ],
                            work,
                            output,
                            f"mutant-build-{len(records)}",
                            options.get("timeout", 180),
                            accepted=(0, 1, 2),
                        )
                    if code:
                        record["outcome"] = "invalid"
                    else:
                        code, log, count = test_project(
                            current,
                            directory,
                            options,
                            output,
                            f"mutant-test-{len(records)}",
                            True,
                        )
                        if count != baseline_count:
                            raise CheckError("变异后的测试数量与基线不符")
                        record["tests"] = count
                        record["test_log"] = str(log)
                        record["outcome"] = "survived" if code == 0 else "killed"
                        executed += 1
                except CheckError as exc:
                    record.update(outcome="error", reason=str(exc))
                finally:
                    path.write_bytes(original)
            records.append(record)
    reviews = options.get("equivalent_reviews", {})
    matched = set()
    counts = {}
    for item in records:
        state = item["outcome"]
        counts[state] = counts.get(state, 0) + 1
        key = item["mutation_id"]
        if state == "survived" and key in reviews:
            item["equivalence_review"] = reviews[key]
            matched.add(key)
    stale = sorted(reviews.keys() - matched)
    issues = [
        finding(
            r["file"],
            r["line"],
            "CPP-MUTATION",
            "变异存活：" + r["original"] + " → " + r["replacement"],
        )
        for r in records
        if r["outcome"] == "survived"
    ]
    incomplete = (
        bool(stale)
        or not executed
        or any(r["outcome"] in {"error", "budget-exhausted"} for r in records)
    )
    return dict(
        status="error" if incomplete else "fail" if issues else "pass",
        findings=issues,
        executed=executed,
        attempted=attempted,
        generated=len(records),
        outcome_counts=counts,
        reviewed_equivalent=len(matched),
        stale_reviews=stale,
        budget=options.get("max_mutants", 30),
        reason=(
            "等价复核与本次存活变异不匹配"
            if stale
            else "无有效变异、预算耗尽或执行错误" if incomplete else ""
        ),
        evidence=save(output, "cpp-mutation", records),
        scope="有限二元算子变异；每项重新构建，不能替代所有 C++ 故障类型或 Mull 全部算子",
    )


def branch_plan(rows):
    """按行和未命中分支类型生成补测建议，不推断分支真假或可达性。

    Args:
        rows: 已合并模板实例且完成计数校验的覆盖率记录。
    """
    plans = []
    for row in rows:
        for line in row["lines"]:
            if line.get("gcovr/noncode"):
                continue
            groups = {"unreached": [], "partial": [], "exception": []}
            for index, branch in enumerate(line.get("branches", [])):
                if branch["count"]:
                    continue
                kind = (
                    "exception"
                    if branch.get("throw") is True
                    else "partial" if line.get("count") else "unreached"
                )
                groups[kind].append(index)
            for kind, indices in groups.items():
                if not indices:
                    continue
                action = {
                    "unreached": "先构造能到达该行的前置状态，再断言输出和后续状态",
                    "partial": "用边界值两侧的输入分别触发条件，逐项改变复合条件并核对输出",
                    "exception": "核对编译器标注的异常路径，对可触发的异常验证资源释放与错误返回",
                }[kind]
                plans.append(
                    dict(
                        file=row["file"],
                        line=line.get("line_number"),
                        kind=kind,
                        indices=indices,
                        missing=len(indices),
                        action=action,
                    )
                )
    return sorted(plans, key=branch_priority)


def branch_priority(plan):
    """先列普通分支，再列异常分支，同级按缺口数量排序。

    Args:
        plan: 一行的一类补测建议。
    """
    return (
        plan["kind"] == "exception",
        -plan["missing"],
        plan["file"],
        plan["line"] or 0,
    )


def coverage_details(rows):
    """按实际 gcovr 记录统计分支和函数，缺少记录时返回未知。

    Args:
        rows: 已按自有源码范围过滤的覆盖率文件记录。
    """
    lines = [
        (row["file"], line)
        for row in rows
        for line in row["lines"]
        if not line.get("gcovr/noncode", False)
    ]
    branches = [
        branch["count"] for _, line in lines for branch in line.get("branches", [])
    ]
    functions = [
        (row["file"], func)
        for row in rows
        for func in row.get("functions", [])
        if not func.get("gcovr/excluded", False)
    ]
    return dict(
        branches=(
            100 * sum(value > 0 for value in branches) / len(branches)
            if branches
            else None
        ),
        functions=(
            100
            * sum(func["execution_count"] > 0 for _, func in functions)
            / len(functions)
            if functions
            else None
        ),
        uncovered_lines=[
            dict(file=name, line=line.get("line_number"))
            for name, line in lines
            if not line.get("count")
        ],
        uncovered_branches=[
            dict(file=name, line=line.get("line_number"), index=index)
            for name, line in lines
            for index, branch in enumerate(line.get("branches", []))
            if branch["count"] == 0
        ],
        uncovered_functions=[
            dict(file=name, name=func.get("demangled_name") or func["name"])
            for name, func in functions
            if not func["execution_count"]
        ],
    )
