"""源码副本、第三方归属和凭据扫描回归。"""

import hashlib

from code_supervisor import audit, config, inventory


def test_build_copy_without_git(tmp_path):
    """无索引副本保留前端构建入口和业务源码，排除构建产物。

    Args:
        tmp_path: 临时工程。
    """
    selected = [
        "ui/build/index.js",
        "ui/src/views/tool/build/index.vue",
        "module/build/src/main/java/Foo.java",
    ]
    for name in selected + [
        "ui/package.json",
        "ui/build/assets/app.js",
        "ui/build/app.min.js",
        "module/build/cache.py",
    ]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    cfg = dict(source=["."], exclude=[])
    files = config.discover(tmp_path, cfg)
    assert set(files) == set(selected)
    assert set(
        inventory.project_inventory(tmp_path, cfg, files, tmp_path)["excluded_sources"]
    ) == {"ui/build/assets/app.js", "ui/build/app.min.js", "module/build/cache.py"}
    assert list(config.walk(tmp_path / "ui/src")) == [tmp_path / selected[1]]


def test_static_three_assets():
    """区分静态目录中的 Three.js 资源与同名业务类。"""
    for file in ("GLTFLoader.js", "OrbitControls.js"):
        assert (
            inventory.source_category("ruoyi-ui/public/modle/js/" + file)
            == "third_party"
        )
        assert inventory.source_category("src/" + file) == "project"
    assert inventory.source_category("public/three.min.js") == "minified"


def test_python_tool_path(tmp_path):
    """工程内路径使用清单键，工程外路径保留原始位置。

    Args:
        tmp_path: 临时工程。
    """
    name = "external/test.py"
    assert audit.diagnostic_path(tmp_path, str(tmp_path / name)) == name
    assert audit.diagnostic_path(tmp_path, "./" + name) == name
    assert audit.diagnostic_path(tmp_path, "../test.py") == str(
        tmp_path.parent / "test.py"
    )


def test_digest_and_password(tmp_path):
    """同一个高熵值在校验和凭据位置分别处理，报告不泄露原值。

    Args:
        tmp_path: 临时工程。
    """
    value = hashlib.sha256(b"fixture").hexdigest()
    (tmp_path / "verify.py").write_text(
        f"for path, digest in [(file, '{value}')]:\n"
        "    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest\n"
        f"if hashlib.sha256(jar.read('entry')).hexdigest() != '{value}': raise ValueError\n"
        f"SHA256 = '{value}'\n"
        f"password = '{value}'\n"
    )
    result = audit.secrets(tmp_path, {}, dict(paths=["verify.py"]), tmp_path)
    assert result["status"] == "fail" and value not in str(result)
    assert {entry["line"] for entry in result["checksums"]} == {1, 3, 4}
    assert {entry["line"] for entry in result["findings"]} == {5}
    assert all(entry["file"] == "verify.py" for entry in result["findings"])


def test_large_sql_stream(tmp_path):
    """分批 SQL 扫描保留末行和行号，相邻批次上下文不产生重复诊断。

    Args:
        tmp_path: 临时工程。
    """
    value = hashlib.sha256(b"fixture").hexdigest()
    (tmp_path / "dump.SQL").write_text(
        "SELECT 1;\n" * 12 + f"SET password = '{value}';\n"
    )
    result = audit.secrets(
        tmp_path, {}, dict(paths=[".", "dump.SQL"], max_bytes=32), tmp_path
    )
    assert result["streamed"] == result["scanned"] == ["dump.SQL"]
    assert (
        result["status"] == "fail"
        and not result["skipped"]
        and value not in str(result)
    )
    assert {entry["line"] for entry in result["findings"]} == {13}
    messages = [entry["message"] for entry in result["findings"]]
    assert len(messages) == len(set(messages))


def test_renamed_addon(tmp_path):
    """自定义目录中复制并重命名的上游加载器通过实现识别。

    Args:
        tmp_path: 临时工程。
    """
    (tmp_path / "plugin.js").write_text("class GLTFLoader extends THREE.Loader {}")
    (tmp_path / "consumer.js").write_text("const model = new THREE.GLTFLoader()")
    cfg = dict(source=["."], exclude=[])
    files = config.discover(tmp_path, cfg)
    result = inventory.project_inventory(tmp_path, cfg, files, tmp_path)
    assert result["source_categories"] == {
        "plugin.js": "third_party",
        "consumer.js": "project",
    }
