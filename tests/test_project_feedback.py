"""多模块工程的源码选择、诊断合并和准备步骤回归。"""

import subprocess
import tomllib
from pathlib import Path

from code_supervisor.cli import command_checks
from code_supervisor.config import discover, load
from code_supervisor.detect import draft
from code_supervisor.frontend import eslint
from code_supervisor.inventory import project_inventory
from code_supervisor.java import java_static
from code_supervisor.reporting import diagnostic_summary, risk_list, sarif
from code_supervisor.tasks import snapshot


def test_tracked_sources_and_snapshot(tmp_path):
    """源码、清单和副本对同名业务目录使用一致的范围。

    Args:
        tmp_path: 隔离工程。
    """
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    selected = [
        "ui/build/index.js",
        "ui/src/views/build/B.vue",
        "mod/src/main/java/log/L.java",
    ]
    for name in selected + [
        "ui/build/stale.js",
        "target/T.java",
        "target/generated/sub/Inner.java",
        "vendor/a.js",
        "skip.py",
    ]:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    subprocess.run(
        ["git", "add", "-f", selected[0], "vendor/a.js", "skip.py"],
        cwd=root,
        check=True,
    )
    cfg = dict(source=["."], exclude=["skip.py"])
    files = discover(root, cfg)
    assert set(files) == set(selected)
    inventory = project_inventory(root, cfg, files, tmp_path)
    assert inventory["outside_source"] == []
    assert inventory["excluded_sources"] == [
        "skip.py",
        "target/T.java",
        "target/generated/sub/Inner.java",
        "ui/build/stale.js",
        "vendor/a.js",
    ]
    copy = snapshot(root, tmp_path, dict(inputs=["ui", "mod"]))
    assert all((copy / name).is_file() for name in selected)
    assert not (copy / "ui/build/stale.js").exists()


def test_diagnostic_identity(tmp_path):
    """同一列的重复出现按次数配对，独立列和不同豁免状态分别报告。

    Args:
        tmp_path: 报告根目录。
    """
    issue = dict(
        file="lib.min.js",
        line=2,
        column=1,
        rule="jsdoc/require-param",
        message="缺少参数",
    )
    rows = [
        dict(
            id="frontend-docs",
            status="fail",
            findings=[issue, issue, dict(issue, column=3)],
        ),
        dict(
            id="parameter-docs",
            status="fail",
            findings=[issue, dict(issue, exception={"reason": "说明"})],
        ),
    ]
    report = dict(
        version="1",
        exit_code=1,
        root=str(tmp_path),
        results=rows,
        inventory=dict(source_categories={"lib.min.js": "minified"}),
    )
    assert diagnostic_summary(report) == dict(
        raw=5, unique=4, duplicates=1, by_category={"minified": 4}
    )
    risks = risk_list(report)
    assert len({item["issue_id"] for item in risks}) == 4
    assert risks[0]["sources"] == ["frontend-docs", "parameter-docs"]
    assert len(sarif(report)["runs"][0]["results"]) == 4
    assert "sources" not in issue


def test_java_semantics(tmp_path):
    """检查反向类型关系和首项返回，同时保留正确遍历。

    Args:
        tmp_path: Java 临时目录。
    """
    (tmp_path / "A.java").write_text("""
class A {
 boolean check(Class<?> c, Object[] items) {
   if(c.getComponentType().isAssignableFrom(String.class)) return true;
   if(String.class.isAssignableFrom(c.getComponentType())) return true;
   for(Object v:items) { if(v instanceof String) return true; }
   for(Object v:items) { Object o=v; return o instanceof String; }
   return false;
 }
}""")
    row = java_static(tmp_path, {"A.java": "java"}, {}, tmp_path)
    assert row["status"] == "pass"
    assert [item["rule"] for item in row["exceptions"]] == [
        "JAVA-ARRAY-ASSIGNABILITY",
        "JAVA-FIRST-ELEMENT",
    ]


def test_maven_preparation(tmp_path):
    """非标准输入目录缺少源码时阻止空构建，不执行候选脚本。

    Args:
        tmp_path: 构建目录。
    """
    folder = tmp_path / "tools/dashboard"
    folder.mkdir(parents=True)
    (folder / "pom.xml").write_text(
        "<project><build><sourceDirectory>../downloads/upstream/java</sourceDirectory></build></project>"
    )
    (folder.parent / "prepare.py").write_text("raise RuntimeError('upstream')")
    (tmp_path / "A.java").touch()
    config = tmp_path / "draft.toml"
    config.write_text(draft(tmp_path))
    cfg = load(tmp_path, config)
    assert cfg["commands"][0]["java_source"] == "tools/downloads/upstream/java"
    (row,) = command_checks(tmp_path, cfg, "full", True, tmp_path)
    assert row["status"] == "error" and row["preparation_scripts"] == [
        "tools/prepare.py"
    ]


def test_nested_frontends(tmp_path, monkeypatch):
    """两个子工程各用本地 ESLint，不能把根目录当作唯一入口。

    Args:
        tmp_path: 临时前端根目录。
        monkeypatch: 替换执行器以核对工作目录。
    """
    import json

    files = {}
    for name in ("old", "next"):
        script = tmp_path / name / "node_modules/eslint/bin/eslint.js"
        script.parent.mkdir(parents=True)
        script.touch()
        files[name + "/app.js"] = "javascript"

    def run(argv, cwd, log, timeout):
        """生成当前子工程的逐文件结果。

        Args:
            argv: 命令行参数。
            cwd: 子工程目录。
            log: 日志位置。
            timeout: 执行时限。
        """
        assert Path(argv[1]).is_relative_to(cwd)
        assert Path(argv[-1]).parent == cwd
        Path(argv[argv.index("--output-file") + 1]).write_text(
            json.dumps([dict(filePath=argv[-1], messages=[])])
        )
        return dict(status="pass")

    monkeypatch.setattr("code_supervisor.frontend.execute", run)
    result = eslint(tmp_path, files, {}, tmp_path)
    assert result["status"] == "pass" and len(result["groups"]) == 2


def test_predicate_chain(tmp_path):
    """沿同类谓词调用检查首项返回，递归、重载和其他接收者不作确定推断。

    Args:
        tmp_path: Java 源码目录。
    """
    (tmp_path / "A.java").write_text("""class A {
 boolean matches(Object o){return o instanceof String;}
 boolean check(Object o){return this.matches(o);}
 boolean cycle(Object o){return cycle(o);}
 boolean overloaded(String o){return o instanceof String;}
 boolean overloaded(Object o){return false;}
 boolean scan(Object[] values,A other){
    for(Object o:values) return check(o);
    for(Object o:values) return other.check(o);
    for(Object o:values) return cycle(o);
    for(Object o:values) return overloaded(o);
    return false;
 }
}""")
    result = java_static(tmp_path, {"A.java": "java"}, {}, tmp_path)
    assert result["status"] == "pass"
    assert [(r["rule"], r["line"]) for r in result["exceptions"]] == [
        ("JAVA-FIRST-ELEMENT", 8)
    ]


def test_build_pipeline(tmp_path):
    """分阶段执行只写副本，准备失败或产品被篡改时不能通过。

    Args:
        tmp_path: 项目和日志的父目录。
    """
    import hashlib

    root = tmp_path / "project"
    root.mkdir()
    (root / "input.txt").write_text("expected")
    (root / "A.java").touch()
    path = root / "supervisor.toml"
    path.write_text("""version=1
checks=["java-static"]
[[commands]]
id="assemble"
inputs=["input.txt"]
java_source="generated/java"
prepare=["{python}","-c","from pathlib import Path; d=Path('generated/java'); d.mkdir(parents=True); (d/'A.java').touch()"]
argv=["{python}","-c","from pathlib import Path; Path('app.jar').write_bytes(Path('input.txt').read_bytes())"]
artifact="app.jar"
verify=["{python}","-c","from pathlib import Path; assert Path('app.jar').read_text()=='expected'"]
""")
    cfg = load(root, path)
    item = cfg["commands"][0]
    assert command_checks(root, cfg, "full", False, tmp_path)[0]["status"] == "not-run"
    for case, changes, expected in [
        ("valid", {}, "pass"),
        ("prepare_error", {"prepare": ["{python}", "-c", "exit(1)"]}, "error"),
        ("no_source", {"prepare": ["{python}", "-c", "pass"]}, "error"),
        ("no_product", {"argv": ["{python}", "-c", "pass"]}, "error"),
        ("build_error", {"argv": ["{python}", "-c", "exit(1)"]}, "fail"),
        (
            "stale",
            {
                "prepare": [
                    *item["prepare"][:2],
                    item["prepare"][-1] + "; Path('app.jar').touch()",
                ]
            },
            "error",
        ),
        (
            "changed",
            {"verify": ["{python}", "-c", "open('app.jar','w').write('bad')"]},
            "error",
        ),
        ("bad_check", {"verify": ["{python}", "-c", "exit(2)"]}, "error"),
    ]:
        folder = tmp_path / case
        folder.mkdir()
        (result,) = command_checks(
            root, dict(commands=[dict(item, **changes)]), "full", True, folder
        )
        assert result["status"] == expected, result
        if case == "valid":
            assert result["artifact_sha256"] == hashlib.sha256(b"expected").hexdigest()
            assert [r["stage"] for r in result["stages"]] == [
                "prepare",
                "argv",
                "verify",
            ]
        elif case in {"prepare_error", "no_source", "stale"}:
            assert len(result["stages"]) == 1
        assert not (root / "app.jar").exists() and not (root / "generated").exists()


def test_detect_pipeline(tmp_path):
    """关联源目录属性、转换脚本与上层调用脚本，不生成自动部署命令。

    Args:
        tmp_path: 临时 Maven 项目。
    """
    (tmp_path / "A.java").touch()
    (tmp_path / "pom.xml").write_text(
        "<project><properties><out>upstream</out></properties><build><sourceDirectory>${project.basedir}/${out}/java</sourceDirectory></build></project>"
    )
    (tmp_path / "convert.py").write_text("folder='upstream'\n# sha256")
    (tmp_path / "start.sh").write_text(
        "fetch URL path\npython3 convert.py --prepare\nmvn -B verify\npython3 convert.py app.jar\n"
    )
    text = draft(tmp_path)
    assert "准备 L2" in text and "构建 L3" in text and "验包 L4" in text
    command = tomllib.loads(text)["commands"][0]
    assert command["java_source"] == "upstream/java"
    assert "prepare" not in command and "start.sh" not in command["argv"]


def test_broken_index(tmp_path):
    """Git 元数据失效时报告错误，避免把索引不可读当作没有跟踪源码。

    Args:
        tmp_path: 无效工作树。
    """
    import pytest

    (tmp_path / ".git").write_text("gitdir: absent")
    with pytest.raises(OSError, match="Git 跟踪清单"):
        discover(tmp_path, dict(source=["."], exclude=[]))
