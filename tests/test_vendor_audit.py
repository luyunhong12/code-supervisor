"""第三方依赖目录证据和清单检查的回归验证。"""

import pytest
from code_supervisor.vendor_audit import digest, validate
from code_supervisor.adapters import advanced_checks


def package(folder):
    """构造带许可证文件的固定依赖。

    Args:
        folder: 新建的依赖目录。
    """
    folder.mkdir(parents=True)
    (folder / "LICENSE").write_text("demo")
    (folder / "core.c").write_text("int v;")
    return dict(
        name="lib",
        folder=folder.name,
        version="1.0",
        source="https://example.org/source",
        license="demo",
        license_file="LICENSE",
        sha256=digest(folder)["sha256"],
    )


@pytest.mark.parametrize(
    "case,rule",
    [
        ("clean", None),
        ("edit", "VENDOR-DRIFT"),
        ("version", "VENDOR-VERSION"),
        ("missing", "VENDOR-MISSING"),
        ("extra", "VENDOR-UNKNOWN"),
        ("license", "VENDOR-LICENSE"),
    ],
)
def test_audit(tmp_path, case, rule):
    """核对内容变动、未登记目录和许可证。

    Args:
        tmp_path: 临时项目。
        case: 模拟场景。
        rule: 预期诊断。
    """
    root = tmp_path / "external"
    item = package(root / "a")
    packages = [item]
    if case == "edit":
        (root / "a/core.c").write_text("int b;")
    if case == "version":
        packages.append(dict(package(root / "b"), version="2.0"))
    if case == "missing":
        packages.append(dict(item, folder="b"))
    if case == "extra":
        (root / "b").mkdir()
    if case == "license":
        item["license_file"] = "missing"
    name = "third-party"
    settings = {name: dict(directory="external", packages=packages)}
    row = advanced_checks(
        tmp_path, dict(checks=[name], settings=settings), {}, tmp_path, "full", False
    )[0]
    assert row["status"] == ("fail" if rule else "pass"), row
    assert [issue["rule"] for issue in row["findings"]] == ([rule] if rule else [])


def test_digest(tmp_path):
    """重命名会改变摘要，符号链接不能直接纳入。

    Args:
        tmp_path: 临时目录。
    """
    folder = tmp_path / "a"
    item = package(folder)
    (folder / "core.c").rename(folder / "b.c")
    assert digest(folder)["sha256"] != item["sha256"]
    (folder / "link").symlink_to(folder / "b.c")
    with pytest.raises(ValueError):
        digest(folder)


@pytest.mark.parametrize(
    "change",
    [
        dict(folder=".."),
        dict(license_file="../file"),
        dict(sha256="bad"),
        dict(source="https://user@example.org"),
    ],
)
def test_invalid(tmp_path, change):
    """检查依赖边界和来源格式。

    Args:
        tmp_path: 临时目录。
        change: 需要拒绝的字段值。
    """
    item = package(tmp_path / "a")
    with pytest.raises(ValueError):
        validate(dict(directory="external", packages=[dict(item, **change)]))


def test_source_scope(tmp_path):
    """包内多层源码可追溯，散落在顶层的源码必须报告。

    Args:
        tmp_path: 项目目录。
    """
    from code_supervisor.vendor_audit import audit

    folder = tmp_path / "external/lib"
    item = package(folder)
    (folder / "src").mkdir()
    (folder / "src/main.py").touch()
    item["sha256"] = digest(folder)["sha256"]
    (folder.parent / "loose.cpp").touch()
    (folder.parent / "README.md").touch()
    result = audit(
        tmp_path,
        {"external/lib/core.c": "cpp"},
        dict(directory="external", packages=[item]),
        tmp_path,
    )
    assert result["status"] == "fail"
    assert [row["rule"] for row in result["findings"]] == ["VENDOR-LOOSE"]
    assert result["vendor_sources"] == {
        "external/lib/core.c": "cpp",
        "external/lib/src/main.py": "python",
    }
    assert result["vendor_outside_source"] == ["external/lib/src/main.py"]
