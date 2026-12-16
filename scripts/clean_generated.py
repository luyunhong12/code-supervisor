"""预览或清理本仓库已完成运行的可再生成文件，保留报告和日志。"""

import argparse
from pathlib import Path
import re


def ordinary(path):
    """要求文件及上级路径均不经过符号链接。

    Args:
        path: 绝对路径。
    """
    return path.is_file() and not path.is_symlink() and path.resolve() == path


def candidates(root, objects=False):
    """仅枚举带门禁标记的缓存和明确选中的历史检查编译中间件。

    Args:
        root: 仓库根目录。
        objects: 是否包含独立报告副本中的编译产物。
    """
    generated = root.resolve() / ".generated"
    if generated.resolve() != generated:
        return
    gate = generated / "commit-gate"
    if gate.is_dir() and not gate.is_symlink():
        for run in gate.iterdir():
            if not re.fullmatch("[0-9a-f]{32}", run.name) or not ordinary(
                run / "index.json"
            ):
                continue
            cache = run / "mypy-cache"
            tag = cache / "CACHEDIR.TAG"
            if not ordinary(tag) or "created by mypy" not in tag.read_text(
                errors="replace"
            ):
                continue
            if not any(ordinary(report) for report in run.glob("*/report.json")):
                continue
            for path in cache.rglob("*"):
                if (
                    path.name.endswith((".data.json", ".meta.json"))
                    or path.name in {"missing_stubs", ".gitignore", "CACHEDIR.TAG"}
                ) and ordinary(path):
                    yield path
    if objects:
        for report in generated.glob("*/????????T??????Z-????????/report.json"):
            if not ordinary(report):
                continue
            for build in report.parent.glob("cpp-*/workspace/build"):
                if build.resolve() != build or not build.is_dir():
                    continue
                for path in build.rglob("*"):
                    if path.suffix not in {".o", ".a"} or not ordinary(path):
                        continue
                    with path.open("rb") as stream:
                        if stream.read(8).startswith((b"\x7fELF", b"!<arch>\n")):
                            yield path


def main():
    """先预览，显式指定 --apply 才删除文件。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="实际删除列出的可再生成文件"
    )
    parser.add_argument(
        "--objects", action="store_true", help="同时清理历史 C++ 编译副本的 .o 和 .a"
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    paths = list(candidates(root, args.objects))
    size = sum(p.stat().st_size for p in paths)
    for folder in sorted({p.relative_to(root).parts[1] for p in paths}):
        print(".generated/" + folder)
    if args.apply:
        for path in paths:
            if not ordinary(path):
                raise ValueError(f"文件已变化 {path}")
            path.unlink()
    print(
        "已清理" if args.apply else "可清理",
        len(paths),
        f"个文件，{size/1024**2:.1f} MiB",
    )


if __name__ == "__main__":
    main()
