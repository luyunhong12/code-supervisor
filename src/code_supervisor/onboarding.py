"""前端工程初始化、锁定依赖安装计划及不执行项目配置的环境诊断。"""

import json
import shutil
import subprocess

BASE = {
    "eslint": "9.39.5",
    "@eslint/js": "9.39.5",
    "globals": "16.5.0",
    "eslint-plugin-jsdoc": "65.7.1",
    "comment-parser": "1.4.7",
    "c8": "12.0.0",
    "jscpd": "4.3.0",
    "typescript": "5.9.3",
    "@typescript-eslint/parser": "8.74.0",
    "@types/node": "24.19.4",
    "dependency-cruiser": "18.9.0",
    "@stryker-mutator/core": "10.1.1",
}
FRAMEWORK = {
    "vitest": "5.1.2",
    "@vitest/coverage-v8": "5.1.2",
    "@stryker-mutator/vitest-runner": "10.1.1",
    "jsdom": "31.0.1",
}
VUE = {
    "vue-eslint-parser": "10.5.1",
    "@vue/compiler-sfc": "3.5.47",
    "eslint-plugin-vue": "10.13.0",
    "vue-tsc": "3.3.14",
    "@vitejs/plugin-vue": "6.1.1",
}
REACT = {
    "eslint-plugin-react": "7.37.5",
    "eslint-plugin-react-hooks": "7.1.1",
    "@types/react": "19.3.3",
    "@types/react-dom": "19.3.0",
    "@vitejs/plugin-react": "6.3.1",
}


# 仅覆盖已知受影响版本；保留旧版 minimatch 的不同 API，修复原因见依赖验证文档。
SECURITY_OVERRIDES = {
    "minimatch@>=7 <11.0.8": "11.0.10",
    "glob@>=9 <14.0.6": "14.0.6",
    "qs@<=6.16.0": "6.17.1",
}


def detect_language(project):
    """从根 POM 或 package.json 推断 Java 工程或前端框架，不加载任何项目代码。

    Args:
        project: 工程目录。
    """
    path = project / "package.json"
    if not path.is_file():
        return (
            "java"
            if any(
                (project / name).is_file()
                for name in (
                    "pom.xml",
                    "build.gradle",
                    "build.gradle.kts",
                    "settings.gradle",
                    "settings.gradle.kts",
                )
            )
            else "all"
        )
    package = json.loads(path.read_text())
    dependencies = {
        **package.get("dependencies", {}),
        **package.get("devDependencies", {}),
    }
    if "vue" in dependencies:
        return "vue"
    if "react" in dependencies:
        return "react"
    from .config import discover

    source = ["src"] if (project / "src").is_dir() else ["."]
    names = discover(project, dict(source=source, exclude=[]))
    return (
        "typescript"
        if any(name.endswith((".ts", ".tsx", ".mts", ".cts")) for name in names)
        else "javascript"
    )


def packages(language):
    """返回所选工具链的固定开发依赖；不添加业务运行时框架。

    Args:
        language: javascript、vue、react 或 frontend。
    """
    result = dict(BASE)
    if language in {"vue", "react", "frontend"}:
        result.update(FRAMEWORK)
    if language in {"vue", "frontend"}:
        result.update(VUE)
    if language in {"react", "frontend"}:
        result.update(REACT)
    return result


def setup_frontend(project, language, install=False):
    """打印安装计划，显式指定 install 时才执行 npm，不自动修复漏洞。

    Args:
        project: 工程目录。
        language: 选择的前端语言或框架。
        install: 是否执行开发依赖安装。
    """
    if not (project / "package.json").is_file():
        raise ValueError("前端安装需要已有 package.json")
    command = ["npm", "install", "--save-dev", "--save-exact", "--ignore-scripts"] + [
        f"{name}@{version}" for name, version in packages(language).items()
    ]
    print(
        json.dumps(
            dict(
                project=str(project),
                command=command,
                install=install,
                overrides=SECURITY_OVERRIDES,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )
    if not install:
        return 0
    manifest = project / "package.json"
    package = json.loads(manifest.read_text())
    overrides = package.setdefault("overrides", {})
    if not isinstance(overrides, dict):
        raise ValueError("package.json overrides 必须是对象")
    for name, version in SECURITY_OVERRIDES.items():
        if name in overrides and overrides[name] != version:
            raise ValueError(f"已有 overrides 与修复版本冲突：{name}；请先审核合并")
    overrides.update(SECURITY_OVERRIDES)
    manifest.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n")
    return (
        0
        if subprocess.run(command, cwd=project, check=False, timeout=600).returncode
        == 0
        else 2
    )


def frontend_doctor(project, language):
    """检查 Node/npm 和本地工具版本，不执行工程配置、测试或网络请求。

    Args:
        project: 目标工程目录。
        language: javascript、vue、react 或 frontend。
    """
    rows = []
    for name in ("node", "npm"):
        path = shutil.which(name)
        row = dict(tool=name, available=bool(path), path=path)
        if path:
            try:
                done = subprocess.run(
                    [path, "--version"], capture_output=True, text=True, timeout=10
                )
                row.update(version=done.stdout.strip(), available=done.returncode == 0)
                if name == "node" and row["available"]:
                    version = tuple(
                        int(v) for v in row["version"].lstrip("v").split(".")[:3]
                    )
                    row["available"] = (
                        version[0] == 22 and version >= (22, 22, 2)
                    ) or version >= (24, 15, 0)
                    row["required"] = "^22.22.2 或 >=24.15.0"
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                row.update(available=False, reason=str(exc))
        rows.append(row)
    for name, recommended in packages(language).items():
        path = project / "node_modules" / name / "package.json"
        row = dict(tool=name, available=False, recommended=recommended)
        try:
            metadata = json.loads(path.read_text())
            row.update(
                available=metadata.get("name") == name
                and bool(metadata.get("version")),
                version=metadata.get("version"),
                engines=metadata.get("engines", {}),
            )
            row["tested_version"] = metadata.get("version") == recommended
        except (OSError, ValueError) as exc:
            row["reason"] = str(exc)
        rows.append(row)
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0 if all(row["available"] for row in rows) else 2


def frontend_template(project, language):
    """生成前端门禁模板，不猜测业务测试范围或自动改写既有构建配置。

    Args:
        project: 工程目录。
        language: javascript、vue 或 react。
    """
    framework = language in {"vue", "react"}
    source = [
        name for name in ("src", "lib", "public") if (project / name).is_dir()
    ] or ["."]
    tests = (
        json.loads((project / "package.json").read_text())
        .get("scripts", {})
        .get("test")
        if (project / "package.json").exists()
        else None
    )
    commands = (
        """\n[[commands]]\nid = "tests"\nargv = ["npm", "test"]\nprofile = "full"\ntimeout = 300\n"""
        if tests
        else "\n# 未发现 npm test：配置 tests 命令后才能满足 full/deep 必需项。\n"
    )
    checks = [
        "eslint",
        "frontend-docs",
        "js-complexity",
        "js-duplicates",
        "js-types",
        "js-dependencies",
        "js-vulnerabilities",
    ]
    text = (
        "version = 1\nname = "
        + json.dumps(project.name)
        + "\nsource = "
        + json.dumps(source)
        + "\nchecks = "
        + json.dumps(checks)
        + '\npolicy = []\n\n[required]\nquick = ["eslint", "frontend-docs", "js-complexity"]\nfull = '
        + json.dumps(checks + ["tests", "js-coverage"])
        + "\ndeep = "
        + json.dumps(checks + ["tests", "js-coverage", "js-mutation"])
        + commands
    )
    text += """
# 覆盖率和变异必须先明确生产源码与测试入口，模板不会将未配置项视为通过。
# 把 js-coverage/js-mutation 加入 checks，再按项目配置 settings；参考前端质量指南。
# [settings.js-coverage]
# runner = "RUNNER"
# files = ["src/example.js"]
# argv = ["npm", "test"] # 仅 c8 runner；Vitest 可填写 config
# [settings.js-mutation]
# runner = "MUTATION"
# files = ["src/example.js"]
# inputs = ["src", "tests", "package.json", "package-lock.json"]
# argv = ["npm", "test"] # command runner；Vitest 需包含构建配置
""".replace("RUNNER", "vitest" if framework else "c8").replace(
        "MUTATION", "vitest" if framework else "command"
    )
    return text


def toolchain_identity(project):
    """记录运行工具版本和锁文件哈希供报告比较，不调用项目代码。

    Args:
        project: 项目根目录。
    """
    import hashlib
    import importlib.metadata

    result = {}
    for name in (
        "black",
        "ruff",
        "coverage",
        "tree-sitter-c",
        "tree-sitter-cpp",
        "tomlkit",
    ):
        try:
            result[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            result[name] = None
    for name in packages("frontend"):
        path = project / "node_modules" / name / "package.json"
        if path.is_file():
            result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    for name in ("package-lock.json", "pnpm-lock.yaml", "yarn.lock"):
        path = project / name
        if path.is_file():
            result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def scaffold_frontend(project, language):
    """补充缺失的 ESLint 和类型配置，保留项目已有配置内容。

    Args:
        project: 工程目录。
        language: JavaScript、Vue 或 React 模板类型。
    """
    imports = "import tsParser from '@typescript-eslint/parser';\nimport js from '@eslint/js';\nimport globals from 'globals';\n"
    entries = [
        "js.configs.recommended",
        "{ files: ['**/*.{js,mjs,cjs,jsx,vue,ts,mts,cts,tsx}'], languageOptions: { globals: { ...globals.browser, ...globals.node } }, rules: { eqeqeq: ['error', 'always'], 'no-eval': 'error', 'no-var': 'error', 'prefer-const': 'error' } }",
    ]
    if language == "vue":
        imports += "import vue from 'eslint-plugin-vue';\n"
        entries.append("...vue.configs['flat/recommended']")
    if language == "react":
        imports += "import react from 'eslint-plugin-react';\nimport hooks from 'eslint-plugin-react-hooks';\n"
        entries.extend(
            [
                "{ ...react.configs.flat.recommended, files: ['**/*.{jsx,tsx}'], settings: { react: { version: 'detect' } } }",
                "{ ...react.configs.flat['jsx-runtime'], files: ['**/*.{jsx,tsx}'] }",
                "{ ...hooks.configs.flat.recommended, files: ['**/*.{js,mjs,jsx,ts,mts,tsx}'] }",
            ]
        )
    entries.append(
        "{ files: ['**/*.{ts,mts,cts,tsx}'], languageOptions: { parser: tsParser }, rules: { 'no-undef': 'off', 'no-unused-vars': 'off' } }"
    )
    if language == "vue":
        entries.append(
            "{ files: ['**/*.vue'], languageOptions: { parserOptions: { parser: tsParser } } }"
        )
    if not any(
        (project / name).exists()
        for name in (
            "eslint.config.js",
            "eslint.config.mjs",
            "eslint.config.cjs",
            "eslint.config.ts",
            ".eslintrc",
            ".eslintrc.json",
            ".eslintrc.js",
            ".eslintrc.cjs",
        )
    ):
        with (project / "eslint.config.mjs").open("x") as stream:
            stream.write(
                "/** @file 项目静态检查入口。 */\n"
                + imports
                + "export default [\n"
                + ",\n".join(entries)
                + "\n];\n"
            )
    if not (project / "tsconfig.json").exists():
        config = dict(
            compilerOptions=dict(
                allowJs=True,
                checkJs=True,
                strict=True,
                noEmit=True,
                target="ES2022",
                module="ESNext",
                moduleResolution="Bundler",
                jsx="react-jsx",
                skipLibCheck=True,
            ),
            include=[
                "**/*.js",
                "**/*.mjs",
                "**/*.cjs",
                "**/*.jsx",
                "**/*.vue",
                "**/*.ts",
                "**/*.mts",
                "**/*.cts",
                "**/*.tsx",
            ],
            exclude=["node_modules", "dist", "coverage", ".generated"],
        )
        with (project / "tsconfig.json").open("x") as stream:
            json.dump(config, stream, indent=2)
