"""前端扫描与报告完整性回归测试。"""

import json

import pytest

from code_supervisor import frontend
from code_supervisor.adapters import advanced_checks
from code_supervisor.config import discover


def test_frontend_scope(tmp_path):
    """识别组件和脚本并排除生成物及符号链接。

    Args:
        tmp_path: 独立工程目录。
    """
    for name in ("a.js", "b.mjs", "c.cjs", "d.jsx", "e.vue", "f.ts", "g.tsx"):
        (tmp_path / name).write_text("")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/out.js").write_text("")
    (tmp_path / "link.js").symlink_to(tmp_path / "a.js")
    files = discover(tmp_path, dict(source=["."], exclude=["a.js"]))
    assert len(files) == 6
    assert set(files.values()) == {"javascript"}


def test_requires_execution_opt_in(tmp_path):
    """不授权时不得加载项目的可执行 ESLint 配置。

    Args:
        tmp_path: 独立工程目录。
    """
    results = advanced_checks(
        tmp_path,
        {"checks": ["eslint"]},
        {"a.vue": "javascript"},
        tmp_path,
        "quick",
        False,
    )
    assert results[0]["status"] == "not-run"


def test_missing_eslint(tmp_path):
    """缺依赖明确报错。

    Args:
        tmp_path: 独立工程目录。
    """
    assert (
        frontend.eslint(tmp_path, {"a.js": "javascript"}, {}, tmp_path)["status"]
        == "error"
    )


@pytest.mark.parametrize(
    "kind,expected",
    [
        ("clean", "pass"),
        ("warning", "fail"),
        ("missing", "error"),
        ("invalid", "error"),
        ("duplicate", "error"),
        ("exit-error", "error"),
    ],
)
def test_report_contract(tmp_path, monkeypatch, kind, expected):
    """拒绝漏扫、损坏、重复及执行失败的报告。

    Args:
        tmp_path: 独立工程目录。
        monkeypatch: 替换工具调用。
        kind: 模拟报告类别。
        expected: 预期状态。
    """
    executable = tmp_path / "node_modules/eslint/bin/eslint.js"
    executable.parent.mkdir(parents=True)
    executable.write_text("")

    def execute(argv, cwd, log, timeout):
        """模拟不同的 ESLint 结果。

        Args:
            argv: 工具调用参数。
            cwd: 执行目录。
            log: 日志文件路径。
            timeout: 超时秒数。
        """
        assert "--no-fix" in argv and "--no-ignore" in argv
        record = {"filePath": str(tmp_path / "a.js"), "messages": []}
        if kind == "warning":
            record["messages"] = [{"message": "ignored", "ruleId": None}]
        records = [] if kind == "missing" else [record]
        if kind == "duplicate":
            records.append(record)
        (tmp_path / "eslint.json").write_text(
            "invalid" if kind == "invalid" else json.dumps(records)
        )
        return {"status": "error" if kind == "exit-error" else "pass"}

    monkeypatch.setattr(frontend, "execute", execute)
    result = frontend.eslint(tmp_path, {"a.js": "javascript"}, {}, tmp_path)
    assert result["status"] == expected


def test_reject_outside_selection(tmp_path):
    """显式子集不能越过扫描范围。

    Args:
        tmp_path: 独立工程目录。
    """
    result = frontend.eslint(
        tmp_path, {"a.js": "javascript"}, {"files": ["../other.js"]}, tmp_path
    )
    assert result["status"] == "error"
