"""识别工程结构并生成可审阅的配置草稿。"""

import re
from xml.etree import ElementTree
import tomlkit
from .config import walk, source_language
from .java.project import java_release
from .inventory import JAVA_BUILD


def draft(root):
    """通过目录、构建清单和源码线索推荐检查，不导入工程代码。

    Args:
        root: 待初始化的项目根目录。
    """
    manifests = []
    features = set()
    languages = set()
    for path in walk(root):
        rel = path.relative_to(root)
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
    doc.add(tomlkit.comment("请补充真实 tests 命令，确认工具和源码范围"))
    doc["version"] = 1
    doc["source"] = ["."]
    doc["checks"] = checks
    doc["required"] = {"full": ["tests"], "deep": ["tests"]}
    doc["settings"] = {"parameter-docs": {"paths": []}}
    if "java" in languages:
        add_java_settings(root, doc)
    if manifests:
        doc["settings"]["ros2-packages"] = {"paths": manifests}
    return tomlkit.dumps(doc)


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
        doc["commands"] = commands
        required.extend(item["id"] for item in commands)
    else:
        required.append("java-build")
    for profile in ("full", "deep"):
        doc["required"].setdefault(profile, []).extend(required)
    doc["required"]["quick"] = ["java-static"]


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
    return commands
