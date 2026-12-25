"""识别工程结构并生成可审阅的配置草稿。"""

import ast
import json
import re
from pathlib import Path
from xml.etree import ElementTree
import tomlkit
import yaml
from .config import walk, source_language
from .java.project import java_release
from .inventory import JAVA_BUILD, source_category


def infrastructure(root, doc):
    """从工程内明确的服务和资源文件生成可审阅的深度检查配置。

    Args:
        root: 源码根目录。
        doc: 待补充的配置草稿。
    """
    from .compose_links import proxy_targets
    from .spring import gateway_document
    from .tasks import CheckError

    services, gateways, mappers, models, proxies = {}, [], [], [], []
    paths = {path.relative_to(root).as_posix(): path for path in walk(root)}
    for name, path in paths.items():
        if path.suffix.lower() in {".glb", ".gltf"}:
            models.append(name)
        if (
            path.name.endswith("Mapper.xml")
            and "resources" in path.parts
            and "<mapper " in path.read_text(errors="replace")
        ):
            mappers.append(name)
        if path.suffix.lower() not in {".yaml", ".yml", ".sql"}:
            continue
        if path.suffix.lower() == ".sql" and "config" not in path.stem.lower():
            continue
        try:
            data = gateway_document(path)
        except (CheckError, yaml.YAMLError, UnicodeError):
            continue
        if not isinstance(data, dict):
            continue
        if path.stem in {"compose", "docker-compose"} and isinstance(
            data.get("services"), dict
        ):
            for proxy, service in data["services"].items():
                if not isinstance(service, dict) or not isinstance(
                    service.get("volumes"), list
                ):
                    continue
                for mount in service["volumes"]:
                    if not isinstance(mount, str):
                        continue
                    local, _, target = mount.partition(":")
                    nginx = (Path(name).parent / local).as_posix()
                    if (
                        nginx in paths
                        and target.startswith("/etc/nginx/")
                        and nginx.endswith(".conf")
                    ):
                        try:
                            proxy_targets(paths[nginx].read_text())
                        except (CheckError, ValueError):
                            doc.add(
                                tomlkit.comment(
                                    f"请人工核对代理配置 {nginx}，未能完整解析"
                                )
                            )
                        else:
                            proxies.append(dict(compose=name, nginx=nginx, proxy=proxy))
        spring = data.get("spring")
        if not isinstance(spring, dict):
            continue
        app = spring.get("application")
        if (
            path.stem == "application"
            and path.parts[-4:-1] == ("src", "main", "resources")
            and isinstance(app, dict)
            and app.get("name")
        ):
            services[path.parents[3].relative_to(root).as_posix()] = name
        cloud = spring.get("cloud")
        if (
            isinstance(cloud, dict)
            and isinstance(cloud.get("gateway"), dict)
            and (
                cloud["gateway"].get("routes")
                or (
                    isinstance(cloud["gateway"].get("server"), dict)
                    and isinstance(cloud["gateway"]["server"].get("webflux"), dict)
                    and cloud["gateway"]["server"]["webflux"].get("routes")
                )
            )
        ):
            gateways.append(name)
    additions = {}
    if models:
        additions["twin-assets"] = {"paths": sorted(models)}
    if len(proxies) == 1:
        additions["compose-links"] = proxies[0]
    if services and "java-static" in doc["checks"]:
        contract = {"services": services, "mappers": sorted(mappers)}
        if len(gateways) == 1:
            contract["gateway"] = gateways[0]
        elif len(gateways) > 1:
            doc.add(tomlkit.comment("存在多个网关配置，请选择部署环境后配置 java-http"))
        settings = {
            "contract": contract,
            "release": doc["settings"]["java-static"]["release"],
        }
        additions["java-spring"] = settings
        if "gateway" in contract and "frontend-docs" in doc["checks"]:
            additions["java-http"] = {**settings, "frontend": "."}
            if len(proxies) == 1:
                additions["java-http"]["nginx"] = proxies[0]["nginx"]
                additions["java-http"]["compose"] = proxies[0]["compose"]
    for check, settings in additions.items():
        doc["checks"].append(check)
        doc["settings"][check] = settings
        doc["required"]["deep"].append(check)


def draft(root):
    """通过目录、构建清单和源码线索推荐检查，不导入工程代码。

    Args:
        root: 待初始化的项目根目录。
    """
    manifests = []
    locks = []
    features = set()
    languages = set()
    for path in walk(root):
        rel = path.relative_to(root)
        if (
            path.name == "package-lock.json"
            and source_category(rel.as_posix()) == "project"
            and (path.parent / "package.json").is_file()
            and not (path.parent / "package.json").is_symlink()
        ):
            locks.append(rel.parent.as_posix())
        if any(
            part in {"third_party", "external", "third-party"} for part in rel.parts
        ):
            features.add("第三方源码")
        if path.name == "package.xml":
            manifests.append(rel.as_posix())
            features.add("ROS 2 候选包")
        if path.suffix in {".yaml", ".yml"}:
            features.add("YAML")
        if path.name.endswith((".launch.py", "_launch.py")):
            features.add("Launch")
        language = source_language(path)
        if language:
            languages.add(language)
        if not language and path.name not in {"CMakeLists.txt", "package.xml"}:
            continue
        text = path.read_text(errors="replace")
        if re.search(r"std::(?:thread|jthread|mutex)|threading\.", text):
            features.add("多线程")
        if re.search(r"ament_add_gtest|gtest/|GoogleTest", text):
            features.add("GoogleTest")
        if "launch_testing" in text:
            features.add("launch_testing")
        for version in re.findall(r"(?:cxx_std_|CMAKE_CXX_STANDARD\s+)(\d+)", text):
            features.add("C++" + version)
    checks = []
    suggestions = set()
    if languages == {"java"} and not manifests:
        return java_template(root)
    if "java" in languages:
        checks.append("java-static")
    if "python" in languages:
        checks.extend(["python-docs", "black", "ruff", "python-cleanup"])
        suggestions.update(["pyright", "mutator"])
    if "cpp" in languages:
        checks.extend(["cpp-docs", "cpp-complexity"])
        suggestions.update(
            [
                "clang-tidy",
                "cpp-coverage",
                "cpp-sanitizers",
                "cpp-build",
                "cpp-mutation",
            ]
        )
        if "多线程" in features:
            suggestions.add("cpp-thread")
    if "javascript" in languages:
        suggestions.update(["js-types", "js-coverage", "js-mutation", "eslint"])
        checks.append("frontend-docs")
    if "YAML" in features:
        suggestions.add("config-contracts")
    if "第三方源码" in features:
        suggestions.update(["dependencies", "third-party"])
    if manifests:
        checks.append("ros2-packages")
        suggestions.update(
            ["ros2-graph", "ros2-parameters", "ros2-callbacks", "ros2-lifecycle"]
        )
        if "Launch" in features:
            checks.append("ros2-launch")
    if not checks:
        raise ValueError("未发现可识别的源码或包清单，请手动选择语言")
    if languages != {"java"}:
        checks.append("parameter-docs")
    doc = tomlkit.document()
    doc.add(tomlkit.comment("扫描线索 " + ", ".join(sorted(languages | features))))
    doc.add(
        tomlkit.comment("建议按工程实际配置后启用 " + ", ".join(sorted(suggestions)))
    )
    doc["version"] = 1
    doc["source"] = ["."]
    if locks and "javascript" in languages:
        checks.append("npm-lock")
    doc["checks"] = checks
    doc["required"] = {"full": ["tests"], "deep": ["tests"]}
    doc["settings"] = {"parameter-docs": {"paths": []}}
    if "npm-lock" in checks:
        doc["settings"]["npm-lock"] = {"paths": sorted(locks)}
    if "java" in languages:
        add_java_settings(root, doc)
    add_test_commands(root, doc)
    if manifests:
        doc["settings"]["ros2-packages"] = {"paths": manifests}
    infrastructure(root, doc)
    return tomlkit.dumps(doc)


def documented_tests(root):
    """只采纳工程文档和 CI 中可核实的测试入口，不拼接 shell 命令。

    Args:
        root: 工程根目录。
    """
    found = set()
    for path in walk(root):
        rel = path.relative_to(root)
        if source_category(rel.as_posix()) != "project":
            continue
        if path.name.lower() == "readme.md":
            snippets = re.findall(r"`([^`\n]+)`", path.read_text(errors="replace"))
        elif rel.parts[:2] == (".github", "workflows") and path.suffix in {
            ".yml",
            ".yaml",
        }:
            snippets = re.findall(
                r"(?m)^[ \t]*-?[ \t]*run:[ \t]*(.+)$", path.read_text(errors="replace")
            )
        else:
            continue
        for snippet in snippets:
            words = snippet.split()
            if len(words) == 3 and words[:2] == ["node", "--test"]:
                name = words[2]
                if not name.endswith((".test.cjs", ".test.mjs", ".test.js")):
                    continue
                runner = "node"
            elif (
                len(words) in (6, 7)
                and words[0] in {"python", "python3"}
                and words[1:5] == ["-m", "unittest", "discover", "-s"]
                and (len(words) == 6 or words[6] == "-v")
            ):
                name = words[5]
                runner = "unittest"
            else:
                continue
            if not re.fullmatch(r"[\w.][\w./-]*", name) or ".." in Path(name).parts:
                continue
            target = root / name
            if (
                not target.resolve().is_relative_to(root.resolve())
                or target.is_symlink()
                or source_category(name) != "project"
            ):
                continue
            if runner == "node" and target.is_file():
                found.add(("node", "--test", "--test-reporter=tap", name))
            elif (
                runner == "unittest"
                and target.is_dir()
                and any(
                    p.name.startswith("test") and p.suffix == ".py"
                    for p in walk(target)
                )
            ):
                found.add(("{python}", "-m", "unittest", "discover", "-s", name, "-v"))
    return sorted(found)


def node_test_roots(root):
    """只识别直接声明 node --test 且存在本地测试文件的包。

    Args:
        root: 待检查工程。
    """
    for manifest in walk(root):
        if (
            manifest.name != "package.json"
            or source_category(manifest.relative_to(root).as_posix()) != "project"
        ):
            continue
        try:
            package = json.loads(manifest.read_text())
        except ValueError:
            continue
        scripts = package.get("scripts") if isinstance(package, dict) else None
        if not isinstance(scripts, dict) or scripts.get("test") != "node --test":
            continue
        folder = manifest.parent
        if any(
            re.search(r"\.test\.[cm]?js$", file.name)
            and source_category(file.relative_to(root).as_posix()) == "project"
            for file in walk(folder)
        ):
            yield folder.relative_to(root).as_posix()


def add_test_commands(root, doc):
    """把实际测试逐项纳入 full 和 deep，未找到入口时保留缺口。

    Args:
        root: 工程根目录。
        doc: 配置草稿。
    """
    tests = [(argv, ".") for argv in documented_tests(root)]
    tests.extend(
        (("node", "--test", "--test-reporter=tap"), folder)
        for folder in node_test_roots(root)
    )
    if not tests:
        doc.add(tomlkit.comment("请补充真实 tests 命令，确认工具和源码范围"))
        return
    commands = doc.setdefault("commands", [])
    for index, (argv, folder) in enumerate(tests, 1):
        name = "tests" if index == 1 else f"tests-{index}"
        commands.append(
            dict(
                id=name,
                argv=list(argv),
                **({"cwd": folder} if folder != "." else {}),
                profile="full",
                timeout=300,
                finding_codes=[1],
                test_format="node-tap" if argv[0] == "node" else "unittest",
            )
        )
        for profile in ("full", "deep"):
            if name not in doc["required"][profile]:
                doc["required"][profile].append(name)


def preparation_plan(root, command):
    """识别本地缓存、准备和验包均有明确证据的 Maven 独立构建。

    Args:
        root: 项目根目录。
        command: 已识别的 Maven 构建命令。
    """
    source = Path(command["java_source"])
    args = command["argv"]
    if args[0] != "mvn" or "-f" not in args:
        return {}
    pom = Path(args[args.index("-f") + 1])
    final = (
        ElementTree.parse(root / pom).findtext("./{*}build/{*}finalName", "").strip()
    )
    if not re.fullmatch(r"[\w.-]+", final):
        return {}
    cache = source.parent.parent
    if cache.name != "downloads" or not source.parent.name.endswith("-src"):
        return {}
    candidates = []
    scripts = preparation_scripts(root, source.as_posix())
    for name in scripts:
        script = Path(name)
        if script.suffix != ".py" or script.parent != cache.parent:
            continue
        text = (root / script).read_text(errors="replace")
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            continue
        calls = {
            ast.unparse(node.func).split(".")[-1]
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
        }
        if not {"prepare", "verify", "sha256"} <= calls or not any(
            isinstance(node, ast.Constant) and node.value == "--prepare"
            for node in ast.walk(tree)
        ):
            continue
        cache_paths = [
            (node.value.left.id, node.value.right.value)
            for node in tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.BinOp)
            and isinstance(node.value.op, ast.Div)
            and isinstance(node.value.left, ast.Name)
            and isinstance(node.value.right, ast.Constant)
            and isinstance(node.value.right.value, str)
        ]
        roots = {key for key, file in cache_paths if file == source.parent.name}
        inputs = [
            file
            for key, file in cache_paths
            if key in roots and re.fullmatch(r"[\w.-]+\.(?:tar\.gz|zip|jar)", file)
        ]
        if not inputs:
            continue
        call = r"(?m)^[ \t]*python3?[ \t]+" + re.escape(name) + r"[ \t]+"
        for caller in scripts:
            if not caller.endswith(".sh"):
                continue
            shell = (root / caller).read_text(errors="replace")
            if not re.search(call + r"--prepare[ \t]*$", shell) or not re.search(
                call + r"[^\n]*" + re.escape(final) + r'\.jar(?:\.tmp)?["\x27]?[ \t]*$',
                shell,
            ):
                continue
            artifact = (pom.parent / "target" / (final + ".jar")).as_posix()
            candidates.append(
                dict(
                    inputs=[
                        name,
                        pom.as_posix(),
                        *((cache / file).as_posix() for file in inputs),
                    ],
                    prepare=["{python}", name, "--prepare"],
                    artifact=artifact,
                    verify=["{python}", name, artifact],
                )
            )
            break
    return candidates[0] if len(candidates) == 1 else {}


def java_template(root):
    """生成以 Java 8 为默认语法版本的检查配置。

    Args:
        root: 用于判断是否存在聚合 POM 的项目根目录。
    """
    doc = tomlkit.document()
    doc["version"] = 1
    doc["source"] = ["."]
    doc["checks"] = ["java-static"]
    doc["settings"] = {}
    doc["required"] = {}
    add_java_settings(root, doc)
    infrastructure(root, doc)
    return tomlkit.dumps(doc)


def add_java_settings(root, doc):
    """为单语言或混合工程补充 Java 语法版本和构建要求。

    Args:
        root: 用于识别根 POM 的目录。
        doc: 待补充的配置草稿。
    """
    doc["settings"]["java-static"] = {"release": java_release(root)}
    required = ["java-static"]
    commands = java_builds(root)
    if commands:
        for command in commands:
            if source := command.get("java_source"):
                command.update(preparation_plan(root, command))
                scripts = list(build_hints(root, source))
                hint = "、".join(scripts) or "未找到直接引用该路径的脚本"
                doc.add(
                    tomlkit.comment(
                        f"构建前核对 {source} 的下载、校验与生成步骤。候选脚本 {hint}"
                    )
                )
        doc["commands"] = commands
        required.extend(item["id"] for item in commands)
    else:
        required.append("java-build")
    for profile in ("full", "deep"):
        doc["required"].setdefault(profile, []).extend(required)
    doc["required"]["quick"] = ["java-static"]


def maven_input(root, pom):
    """查找显式源目录，保留 Maven 自身生成源码的生命周期。

    Args:
        root: 项目根目录。
        pom: 独立 Maven 入口。
    """
    try:
        tree = ElementTree.parse(root / pom)
    except ElementTree.ParseError:
        return None
    source = tree.findtext("./{*}build/{*}sourceDirectory", "").strip()
    properties = {
        entry.tag.split("}")[-1]: (entry.text or "").strip()
        for entry in tree.findall("./{*}properties/*")
    }

    def replace_property(match):
        """保留未定义的 Maven 属性。

        Args:
            match: 源码路径中的属性引用。
        """
        value = properties.get(match[1], match[0])
        return value if len(value) <= 4096 else match[0]

    for _ in range(min(len(properties), 32)):
        if len(source) > 4096:
            return None
        expanded = re.sub(r"\$\{([^{}]+)\}", replace_property, source)
        if expanded == source or len(expanded) > 4096:
            break
        source = expanded
    if not source or any(
        (phase.text or "").strip()
        in {"initialize", "generate-sources", "process-sources"}
        for phase in tree.findall(
            "./{*}build/{*}plugins/{*}plugin/{*}executions/{*}execution/{*}phase"
        )
    ):
        return None
    relative = source.removeprefix("${project.basedir}/").removeprefix("${basedir}/")
    if "${" in relative:
        return None
    directory = (root / pom.parent / relative).resolve()
    if directory.is_relative_to(root.resolve()):
        return directory.relative_to(root.resolve()).as_posix()
    return None


def preparation_scripts(root, source):
    """查找引用生成目录的工程脚本，只提供线索，不执行。

    Args:
        root: 项目目录。
        source: 自定义源码目录。
    """
    parts = Path(source).parts
    tokens = [
        part
        for part in parts[-3:]
        if len(part) > 4 and part not in {"downloads", "generated", "sources"}
    ]
    scripts = {}
    for path in walk(root):
        if path.suffix in {".sh", ".py", ".ps1"}:
            scripts[path.relative_to(root).as_posix()] = path.read_text(
                errors="replace"
            )
    direct = {
        name for name, text in scripts.items() if any(token in text for token in tokens)
    }
    callers = {
        name
        for name, text in scripts.items()
        if any(script in text for script in direct)
    }
    return sorted(direct | callers)


def build_hints(root, source):
    """仅摘录阶段名称和行号，不把未审阅的脚本或凭据写入可执行命令。

    Args:
        root: 工程根目录。
        source: Maven 非标准源码位置。
    """
    patterns = [
        ("下载", r"^\s*(?:fetch|curl|wget)\s+"),
        ("校验", r"sha256|sha512|--verify"),
        ("准备", r"--prepare|--generate"),
        ("构建", r"\bmvnw?\s+.*\b(?:package|verify)\b"),
        ("验包", r"\bpython3?\s+\S+\.py\s+.*\.jar"),
    ]
    for name in preparation_scripts(root, source):
        lines = (root / name).read_text(errors="replace").splitlines()
        phases = []
        for number, line in enumerate(lines, 1):
            if not line.strip().startswith("#"):
                phases.extend(
                    f"{label} L{number}"
                    for label, pattern in patterns
                    if re.search(pattern, line)
                )
        yield name + " " + "、".join(phases)


def java_builds(root):
    """识别独立构建入口，避免重复执行聚合 POM 已声明的子模块。

    Args:
        root: 项目目录。
    """
    paths = {path.relative_to(root) for path in walk(root) if path.name in JAVA_BUILD}
    poms = {p for p in paths if p.name == "pom.xml"}
    modules = set()
    for pom in poms:
        try:
            tree = ElementTree.parse(root / pom)
        except ElementTree.ParseError:
            continue
        for node in tree.findall("./{*}modules/{*}module"):
            sub = pom.parent / (node.text or "").strip()
            if pom.parent in sub.parents and ".." not in sub.parts:
                modules.add(sub / "pom.xml")
    gradle = {p.parent for p in paths if p.name.startswith(("build.", "settings."))}
    commands = []
    for kind, folders in (
        ("maven-verify", {p.parent for p in poms - modules}),
        ("gradle-build", gradle),
    ):
        for index, folder in enumerate(sorted(folders)):
            prefix = "./" + folder.as_posix() if folder.parts else "."
            wrapper = "mvnw" if kind == "maven-verify" else "gradlew"
            launcher = "mvn" if kind == "maven-verify" else "gradle"
            for base in (folder, *folder.parents):
                if base / wrapper in paths:
                    launcher = "./" + (base / wrapper).as_posix()
                    break
            if kind == "maven-verify":
                target = ["-f", prefix + "/pom.xml"] if folder.parts else []
                argv = [launcher, "-B", "-ntp", *target, "verify"]
            else:
                argv = [
                    launcher,
                    "--no-daemon",
                    "--console=plain",
                    "--project-cache-dir",
                    "{gradle_cache}",
                    "-p",
                    prefix,
                    "build",
                ]
            commands.append(
                dict(
                    id=kind if not index else f"{kind}-{index+1}",
                    argv=argv,
                    profile="full",
                    timeout=600,
                    finding_codes=[],
                )
            )
            if kind == "maven-verify":
                source = maven_input(root, folder / "pom.xml")
                if source:
                    commands[-1]["java_source"] = source
    return commands
