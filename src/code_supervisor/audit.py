"""类型、依赖边界、源码安全、凭据与依赖漏洞的独立检查。"""

import ast
from collections import Counter
import importlib.util
import json
import os
import sys
import tomllib
from itertools import islice
import re
from pathlib import Path

from packaging.utils import canonicalize_name
from packaging.version import Version

from .checks import finding
from .config import inside, walk
from .tasks import CheckError, run, save, selected_files, tool


def diagnostic_path(root, filename):
    """统一 Python 工具输出中的路径，保留工程外文件的绝对位置。

    Args:
        root: 工程根目录。
        filename: 工具报告的文件名。
    """
    path = (root / Path(filename)).resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)


def pyright_environment(root, options, output):
    """优先使用调用者指定的解释器，自动发现环境时只传递目录配置。

    Args:
        root: 工程根目录。
        options: Pyright 选项。
        output: 本次检查独立证据目录。
    """
    explicit = os.environ.get("SUPERVISOR_PYRIGHT_PYTHON")
    args = []
    if options.get("config"):
        args = ["--project", str(inside(root, options["config"]))]
    if explicit:
        python = Path(explicit)
        if (
            not python.is_absolute()
            or not python.is_file()
            or not os.access(python, os.X_OK)
        ):
            raise CheckError("SUPERVISOR_PYRIGHT_PYTHON 需要可执行解释器的绝对路径")
        return args + ["--pythonpath", explicit], explicit
    if args:
        return args, "显式配置"
    environments = [
        path
        for path in (root / ".venv", root / "venv")
        if not path.is_symlink() and (path / "pyvenv.cfg").is_file()
    ]
    if len(environments) != 1:
        return [], "默认环境" if not environments else "多个候选环境，请明确指定解释器"
    data = {}
    config = root / "pyrightconfig.json"
    if config.is_file():
        if config.is_symlink():
            return [], "项目配置"
        try:
            data = json.loads(config.read_text())
        except ValueError:
            return [], "项目配置"
        if not isinstance(data, dict) or {"venv", "venvPath", "extends"}.intersection(
            data
        ):
            return [], "项目配置"
    elif (root / "pyproject.toml").is_file():
        project = root / "pyproject.toml"
        if project.is_symlink() or "pyright" in tomllib.loads(project.read_text()).get(
            "tool", {}
        ):
            return [], "项目配置"
    env = environments[0]
    extras = data.get("extraPaths", [])
    if not isinstance(extras, list) or not all(
        isinstance(name, str) for name in extras
    ):
        return [], "项目配置"
    generated = {"extraPaths": [str(root), *[str(root / name) for name in extras]]}
    if config.is_file():
        generated["extends"] = str(config)
    settings = (env / "pyvenv.cfg").read_text()
    if re.search(r"(?im)^include-system-site-packages\s*=\s*true\s*$", settings):
        base = Path(sys.executable).resolve()
        version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        packages = env / "lib" / version / "site-packages"
        if (env / "bin/python").resolve() != base or not packages.is_dir():
            return [], "共享系统依赖的环境需指定 SUPERVISOR_PYRIGHT_PYTHON"
        # 仅调用工具自身的基础解释器，项目环境只提供静态包搜索路径。
        args = ["--pythonpath", str(base)]
        generated["extraPaths"].append(str(packages))
    else:
        generated.update(venvPath=str(root), venv=env.name)
    path = save(output, "pyright-project", generated)
    return ["--project", str(Path(path).resolve()), *args], str(env)


def pyright(root, files, options, output):
    """运行 Pyright JSON 诊断，拒绝零文件分析或损坏结果。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    names = selected_files(root, files, options, "python")
    command = [tool("pyright"), "--outputjson"]
    arguments, environment = pyright_environment(root, options, output)
    command += arguments
    command += [str(root / name) for name in names]
    log, _ = run(
        command, root, output, "pyright", options.get("timeout", 120), accepted=(0, 1)
    )
    data = json.loads(log.read_text())
    if data["summary"]["filesAnalyzed"] == 0:
        raise CheckError("Pyright 没有分析文件")
    issues = [
        finding(
            diagnostic_path(root, item["file"]),
            item["range"]["start"]["line"] + 1,
            item.get("rule", "PYRIGHT"),
            item["message"],
        )
        for item in data["generalDiagnostics"]
        if item["severity"] in {"error", "warning"}
    ]
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        evidence=save(output, "pyright", data),
        python_environment=environment,
        scope=f"Pyright 静态类型分析，环境 {environment}，保留缺失导入与存根诊断",
    )


def dependencies(root, files, options, output):
    """按显式禁止规则检查 Python 导入和 C++ include，不自动认可现有依赖。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    rules = options.get("forbidden", [])
    include_rules = options.get("include_forbidden", [])
    if not rules and not include_rules:
        raise CheckError("未配置 forbidden 或 include_forbidden 依赖规则")
    roots = [inside(root, name) for name in options.get("module_roots", ["."])]
    issues = []
    edges = []
    for name, language in files.items():
        path = root / name
        if language == "python":
            base = next((base for base in roots if path.is_relative_to(base)), None)
            if base is None:
                continue
            parts = path.relative_to(base).with_suffix("").parts
            module = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
            package = module if parts[-1] == "__init__" else module.rpartition(".")[0]
            for node in ast.walk(ast.parse(path.read_text())):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    prefix = node.module or ""
                    if node.level:
                        try:
                            prefix = importlib.util.resolve_name(
                                "." * node.level + prefix, package
                            )
                        except (ValueError, ImportError) as exc:
                            raise CheckError(f"{name}:{node.lineno}: {exc}") from exc
                    names = [prefix] + [prefix + "." + a.name for a in node.names]
                for target in names:
                    edges.append(
                        dict(source=module, target=target, file=name, line=node.lineno)
                    )
                    for rule in rules:
                        if prefix_matches(module, rule["from"]) and prefix_matches(
                            target, rule["to"]
                        ):
                            issues.append(
                                finding(
                                    name,
                                    node.lineno,
                                    "DEPENDENCY",
                                    f"{module} 不允许依赖 {target}",
                                )
                            )
        elif language == "cpp":
            for line, text in enumerate(path.read_text().splitlines(), 1):
                match = re.match(r'\s*#\s*include\s*[<"]([^>"]+)', text)
                if match:
                    edges.append(
                        dict(source=name, target=match[1], file=name, line=line)
                    )
                    for rule in include_rules:
                        if name.startswith(rule["from"]) and match[1].startswith(
                            rule["to"]
                        ):
                            issues.append(
                                finding(
                                    name,
                                    line,
                                    "DEPENDENCY",
                                    f"不允许 include {match[1]}",
                                )
                            )
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        dependency_edges=edges,
        evidence=save(output, "dependencies", edges),
        scope="显式禁止的静态导入/include；动态加载与职责合理性仍需审查",
    )


def prefix_matches(name, prefix):
    """只匹配完整模块边界，不将 core_extra 当作 core。

    Args:
        name: 待匹配的完整模块或依赖名称。
        prefix: 允许按点号边界匹配的模块或依赖前缀。
    """
    return name == prefix or name.startswith(prefix + ".")


def security(root, files, options, output):
    """用 Bandit 扫描 Python 安全模式，保留问题而不自动修复。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    names = selected_files(root, files, options, "python")
    path = output / "bandit.json"
    run(
        [
            tool("bandit"),
            "-f",
            "json",
            "-o",
            str(path),
            *[str(root / name) for name in names],
        ],
        root,
        output,
        "bandit",
        options.get("timeout", 120),
        accepted=(0, 1),
    )
    data = json.loads(path.read_text())
    if data.get("errors"):
        raise CheckError(f'Bandit 有扫描错误：{data["errors"]}')
    issues = [
        finding(
            diagnostic_path(root, item["filename"]),
            item["line_number"],
            item["test_id"],
            item["issue_text"],
        )
        for item in data["results"]
    ]
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        evidence=str(path),
        scope="Bandit Python 模式检测；候选需审查，不代表完整安全审计",
    )


def file_hexdigest(call):
    """仅认可实际读取文件内容计算的 SHA 校验值。

    Args:
        call: 比较式一侧的 Python 表达式。
    """
    if (
        not isinstance(call, ast.Call)
        or not isinstance(call.func, ast.Attribute)
        or call.func.attr != "hexdigest"
    ):
        return False
    digest = call.func.value
    if (
        not isinstance(digest, ast.Call)
        or len(digest.args) != 1
        or ast.unparse(digest.func) not in {"hashlib.sha256", "hashlib.sha512"}
    ):
        return False
    data = digest.args[0]
    return (
        isinstance(data, ast.Call)
        and isinstance(data.func, ast.Attribute)
        and data.func.attr in {"read", "read_bytes"}
    )


def python_digests(source):
    """定位直接校验或在文件清单中逐项校验的 Python 摘要。

    Args:
        source: 完整 Python 文本。
    """
    try:
        tree = ast.parse(source)
    except (ValueError, SyntaxError):
        return set()
    found = set()
    for node in ast.walk(tree):
        if (
            not isinstance(node, ast.Compare)
            or len(node.ops) != 1
            or not isinstance(node.ops[0], (ast.Eq, ast.NotEq))
        ):
            continue
        left, right = node.left, node.comparators[0]
        if file_hexdigest(left):
            expected = right
        elif file_hexdigest(right):
            expected = left
        else:
            continue
        if isinstance(expected, ast.Constant):
            found.add((expected.lineno, expected.value))
        elif isinstance(expected, ast.Name) and expected.id.lower() in {
            "sha256",
            "sha512",
            "digest",
            "checksum",
        }:
            found.update(loop_digests(tree, expected))
    return found


def loop_digests(tree, expected):
    """仅提取摘要变量对应的元组列，保留其他字段的凭据候选。

    Args:
        tree: 模块语法树。
        expected: 摘要比较使用的变量。
    """
    for loop in ast.walk(tree):
        if (
            not isinstance(loop, ast.For)
            or not isinstance(loop.iter, (ast.List, ast.Tuple))
            or not isinstance(loop.target, ast.Tuple)
            or expected not in ast.walk(loop)
        ):
            continue
        for i, target in enumerate(loop.target.elts):
            if not isinstance(target, ast.Name) or target.id != expected.id:
                continue
            for row in loop.iter.elts:
                if (
                    isinstance(row, (ast.Tuple, ast.List))
                    and len(row.elts) > i
                    and isinstance(row.elts[i], ast.Constant)
                ):
                    yield row.elts[i].lineno, row.elts[i].value


def credential_candidates(path, limit):
    """大 SQL 按完整行读取并保留检测插件的前后五行上下文。

    Args:
        path: 待检查文件路径。
        limit: 常规文件大小上限和 SQL 分批读取提示。
    """
    from detect_secrets.core.scan import _process_line_based_plugins, scan_file

    if path.stat().st_size <= limit:
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines()
        digests = None
        for secret in scan_file(str(path)):
            number = secret.line_number
            if digests is None:
                digests = python_digests(source) if path.suffix == ".py" else set()
            line = lines[number - 1] if 0 < number <= len(lines) else ""
            value = secret.secret_value
            checksum = (
                secret.type == "Hex High Entropy String"
                and len(value) in {64, 128}
                and not re.search(
                    r"passw|token|secret|credential|api[_-]?key", line, re.I
                )
                and (
                    (number, value) in digests
                    or re.fullmatch(
                        r"""\s*["']?(?:[\w.-]+[_-])?(?:sha256|sha512|checksum)["']?\s*[:=]\s*["']?(?:sha(?:256|512):)?"""
                        + re.escape(value)
                        + r"""["']?\s*[,;]?\s*""",
                        line,
                        re.I,
                    )
                    is not None
                )
            )
            yield number, secret.type, checksum
        return

    with path.open(encoding="utf-8") as stream:
        offset = 0
        before = []
        current = stream.readlines(limit)
        while current:
            after = list(islice(stream, 5))
            lines = before + current + after[:5]
            for secret in _process_line_based_plugins(
                list(enumerate(lines, 1)), str(path)
            ):
                position = secret.line_number - len(before)
                if 0 < position <= len(current):
                    yield offset + position, secret.type, False
            offset += len(current)
            before = (before + current)[-5:]
            current = after + stream.readlines(limit)


def secrets(root, files, options, output):
    """本地扫描指定文本范围中的凭据，报告仅保存类型与位置，不保存密钥值。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    from detect_secrets.settings import default_settings

    paths = options.get("paths")
    if not paths:
        raise CheckError("secrets 须明确 paths，建议包含源码、配置和工作流")
    limit = options.get("max_bytes", 1048576)
    issues = []
    checksums = []
    streamed = []
    seen = set()
    scanned = []
    skipped = []
    with default_settings() as settings:
        settings.disable_filters(
            "detect_secrets.filters.common.is_ignored_due_to_verification_policies"
        )
        for name in paths:
            base = inside(root, name)
            for path in [base] if base.is_file() else walk(base):
                if path.is_symlink():
                    continue
                relative = path.relative_to(root).as_posix()
                if relative in seen:
                    continue
                seen.add(relative)
                large = path.stat().st_size > limit
                if large and path.suffix.lower() != ".sql":
                    skipped.append(relative)
                    continue
                try:
                    for number, kind, checksum in credential_candidates(path, limit):
                        if checksum:
                            checksums.append(
                                dict(file=relative, line=number, reason="校验摘要")
                            )
                        else:
                            issues.append(
                                finding(
                                    relative,
                                    number,
                                    "SECRET",
                                    f"疑似凭据类型：{kind}；值已隐藏",
                                )
                            )
                except UnicodeError:
                    if path.suffix.lower() == ".sql":
                        skipped.append(relative)
                    continue
                scanned.append(relative)
                if large:
                    streamed.append(relative)
    if not scanned:
        raise CheckError("凭据扫描没有文本输入")
    return dict(
        status="error" if skipped else "fail" if issues else "pass",
        findings=issues,
        scanned=scanned,
        streamed=streamed,
        checksums=checksums,
        skipped=skipped,
        reason="文件过大或 SQL 编码无效，扫描未完成" if skipped else "",
        scope="当前文本工作区，不扫描 Git 历史；可能有误报或漏报",
    )


def dependency_identity(name, version):
    """规范化包名和版本，用于比对清单与工具报告中的同一依赖。

    Args:
        name: 有效的 Python 发行包名字符串。
        version: PEP 440 版本字符串，允许等价的版本写法。
    """
    if not isinstance(name, str) or not isinstance(version, str):
        raise CheckError("依赖名称和版本必须是字符串")
    try:
        return canonicalize_name(name, validate=True), Version(version)
    except ValueError as exc:
        raise CheckError(f"依赖名称或版本无效：{name}=={version}") from exc


def audited_dependencies(data, expected):
    """验证漏洞报告结构与依赖身份，拒绝缺失结果或用重复项补足数量。

    Args:
        data: 本次工具生成的 JSON 报告。
        expected: 清单中规范化依赖身份的计数映射。
    """
    if not isinstance(data, dict) or not isinstance(data.get("dependencies"), list):
        raise CheckError("漏洞报告必须包含 dependencies 数组")
    deps = data["dependencies"]
    identities = []
    for dep in deps:
        if not isinstance(dep, dict) or "skip_reason" in dep:
            raise CheckError("依赖报告无效或部分依赖没有完成漏洞查询")
        identities.append(dependency_identity(dep.get("name"), dep.get("version")))
        vulns = dep.get("vulns")
        if not isinstance(vulns, list):
            raise CheckError("依赖报告缺少有效的 vulns 数组")
        for vuln in vulns:
            if (
                not isinstance(vuln, dict)
                or not isinstance(vuln.get("id"), str)
                or not vuln["id"].strip()
            ):
                raise CheckError("漏洞条目必须包含非空字符串 id")
    if Counter(identities) != expected:
        raise CheckError("漏洞报告的依赖名称、版本或数量与清单不一致")
    return deps


def vulnerabilities(root, files, options, output):
    """审计明确固定版本的 Python 依赖清单，网络或解析失败不能算通过。

    Args:
        root: 工程根目录，调用方应传入已解析的绝对路径。
        files: 本次扫描得到的相对源码路径到语言的映射。
        options: 当前检查器的配置项，使用其声明的默认值补齐可选项。
        output: 本次检查的独立输出目录，调用前应已创建。
    """
    lock = inside(root, options["requirements"])
    lines = [
        line.strip()
        for line in lock.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    if not lines or any(
        not re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+!-]+", line) for line in lines
    ):
        raise CheckError(
            "依赖审计须提供纯 name==version 的完整锁定清单，不执行安装脚本"
        )
    expected = Counter(dependency_identity(*line.split("==")) for line in lines)
    path = output / "pip-audit.json"
    _, code = run(
        [
            tool("pip-audit"),
            "--disable-pip",
            "--no-deps",
            "-r",
            str(lock),
            "-f",
            "json",
            "-o",
            str(path),
        ],
        root,
        output,
        "pip-audit",
        options.get("timeout", 120),
        accepted=(0, 1),
    )
    data = json.loads(path.read_text())
    deps = audited_dependencies(data, expected)
    issues = [
        finding(
            str(lock),
            1,
            v["id"],
            f'{d["name"]}=={d["version"]} 已知漏洞；可用修复版本 {v.get("fix_versions",[])}',
        )
        for d in deps
        for v in d["vulns"]
    ]
    if bool(code) != bool(issues):
        raise CheckError("漏洞审计退出码与报告结果不一致")
    return dict(
        status="fail" if issues else "pass",
        findings=issues,
        evidence=str(path),
        scope="仅清单中的 Python 包已知漏洞；不覆盖 ROS/系统包与未知漏洞",
    )
