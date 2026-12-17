"""清理仅针对已结束的带标记运行。"""

from pathlib import Path
import runpy


def test_clean_scope(tmp_path, capsys):
    """验证缓存标志、报告、二进制格式及链接边界。

    Args:
        tmp_path: 隔离仓库。
        capsys: 读取预览结果。
    """
    select = runpy.run_path(
        str(Path(__file__).parents[1] / "scripts/clean_generated.py")
    )["candidates"]
    base = tmp_path / ".generated"
    run = base / "commit-gate" / ("0" * 32)
    cache = run / "mypy-cache"
    cache.mkdir(parents=True)
    (run / "index.json").write_text("{}")
    tag = cache / "CACHEDIR.TAG"
    tag.write_text("created by mypy")
    data = cache / "file.meta.json"
    data.write_text("{}")
    (cache / "keep.log").write_text("keep")
    (cache / "alias.data.json").symlink_to(data)
    assert not list(select(tmp_path))
    (run / "report").mkdir()
    (run / "report/report.json").write_text("{}")
    report = base / "demo/20261216T123456Z-aabbccdd"
    build = report / "cpp-build/workspace/build"
    build.mkdir(parents=True)
    (report / "report.json").write_text("{}")
    obj = build / "demo.o"
    obj.write_bytes(b"\x7fELFdata")
    (build / "manual.o").write_text("keep")
    (build / "log.txt").write_text("keep")
    assert set(select(tmp_path)) == {tag, data}
    assert set(select(tmp_path, True)) == {tag, data, obj}
    import sys
    from unittest.mock import patch

    main = runpy.run_path(
        str(Path(__file__).parents[1] / "scripts/clean_generated.py")
    )["main"]
    main.__globals__["__file__"] = str(tmp_path / "scripts/clean_generated.py")
    data.write_bytes(b"0" * 1048576)
    with patch.object(sys, "argv", ["clean"]):
        main()
    preview = capsys.readouterr().out
    assert ".generated/commit-gate" in preview and "1.0 MiB" in preview
    assert data.exists()
    with patch.object(sys, "argv", ["clean", "--apply"]):
        main()
    assert not data.exists() and not tag.exists() and obj.exists()
