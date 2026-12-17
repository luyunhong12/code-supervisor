#!/usr/bin/env bash
# 将本地 full 报告对应的检查器复制到独立安装中，原子切换后续扫描。
set -euo pipefail
if (( $# != 2 )); then
    echo "用法: bash scripts/pin_scanner.sh 独立安装目录 full报告.json" >&2
    exit 2
fi
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
base="$(cd -- "$1" && pwd -P)"
if [[ "$base/" == "$root/"* || "$root/" == "$base/"* ]]; then
    echo "扫描安装与开发目录必须独立" >&2
    exit 2
fi
for dep in .venv .tools node_modules; do
    if [[ ! -d "$base/$dep" || -L "$base/$dep" || "$base/$dep" -ef "$root/$dep" ]]; then
        echo "请先独立安装 $base/$dep" >&2
        exit 2
    fi
done
"$base/.venv/bin/python" -I - "$root" "$base" "$2" <<'PY'
import hashlib
import json
from pathlib import Path
import sys
import tempfile

root, base, report = map(Path, sys.argv[1:])
data = json.loads(report.read_text(encoding="utf-8"))
if (Path(data["root"]).resolve() != root or data["profile"] != "full"
        or data["exit_code"] != 0 or data["source_unchanged"] is not True
        or Path(data["config"]).resolve() != root / "supervisor.toml"
        or hashlib.sha256((root / "supervisor.toml").read_bytes()).hexdigest() != data["config_sha256"]
        or not any(r["id"] == "tests" and r["status"] == "pass" and r.get("tests", 0) > 0 for r in data["results"])):
    sys.exit("需要本仓库使用 supervisor.toml 且测试通过的 full 报告")
source = root / "src/code_supervisor"
paths = {p.relative_to(root).as_posix() for p in source.rglob("*")
         if p.is_file() and "__pycache__" not in p.parts}
expected = {p for p in data["hashes"] if p.startswith("src/code_supervisor/")}
if not paths or paths != expected:
    sys.exit("报告与检查器文件清单不匹配")
storage = base / ".generated/scanners"
if storage.resolve() != storage:
    sys.exit("扫描版本目录不可通过符号链接跳转")
storage.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=storage) as temporary:
    work = Path(temporary)
    target = work / "snapshot"
    for name in sorted(paths):
        path = root / name
        content = path.read_bytes()
        if path.is_symlink() or not path.resolve().is_relative_to(source) or hashlib.sha256(content).hexdigest() != data["hashes"][name]:
            sys.exit("检查后文件已变化或路径无效 " + name)
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    for dep in (".tools", "node_modules"):
        (target / dep).symlink_to(base / dep, target_is_directory=True)
    (target / "report.json").write_text(json.dumps(data, ensure_ascii=False))
    release = storage / ("scan-" + work.name)
    target.rename(release)
    launcher = work / "supervisor-stable"
    launcher.write_text("""#!/usr/bin/env bash
set -euo pipefail
storage="$(dirname -- "$(realpath -- "$0")")"
base="$(realpath -- "$storage/../..")"
snapshot="$(realpath -e -- "$storage/current")"
unset PYTHONPATH PYTHONHOME FRONTEND_NODE_MODULES
export PATH="$base/.venv/bin:${JAVA_HOME:+$JAVA_HOME/bin:}$base/.tools:$PATH"
exec "$base/.venv/bin/python" -I -c '
import sys
from pathlib import Path
sys.argv[0] = "supervisor-stable"
source = sys.argv.pop(1)
sys.path.insert(0, source)
from code_supervisor import cli
if Path(cli.__file__).resolve().parent != Path(source) / "code_supervisor":
    sys.exit("扫描副本加载失败")
sys.exit(cli.main())
' "$snapshot/src" "$@"
""")
    launcher.chmod(0o755)
    launcher.replace(storage / launcher.name)
    link = work / "current"
    link.symlink_to(release, target_is_directory=True)
    link.replace(storage / "current")
    print("已固定扫描版本", data["rule_set_version"], release)
PY
