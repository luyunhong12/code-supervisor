#!/usr/bin/env bash
# 构建两种分发包；从源码包重建，再在工程之外验证干净 wheel 安装。
set -euo pipefail
unset PYTHONPATH
release_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
release_python="${PYTHON:-$release_root/.venv/bin/python}"
release_output="${1:-$release_root/.generated/release}"
mkdir -p "$release_output"
release_output="$(cd "$release_output" && pwd)"
release_work="$(mktemp -d)"
trap 'rm -rf "$release_work"' EXIT
"$release_python" -m build --outdir "$release_work/dist" "$release_root"
"$release_python" -m twine check --strict "$release_work"/dist/*
mkdir "$release_work/source"
tar -xzf "$release_work"/dist/*.tar.gz -C "$release_work/source"
"$release_python" -m build --wheel --outdir "$release_work/rebuilt" "$release_work"/source/*
# 由外层 pip 安装到干净环境，也适用于系统没有 ensurepip 的主机。
"$release_python" -m venv --without-pip "$release_work/installed"
"$release_python" -m pip --python "$release_work/installed/bin/python" install "$release_work"/rebuilt/*.whl
export FRONTEND_NODE_MODULES="${FRONTEND_NODE_MODULES:-$release_root/examples/frontend-demo/node_modules}"
cd "$release_work"
unset PYTHONPATH
"$release_work/installed/bin/python" - <<'PY'
from pathlib import Path
from importlib.resources import files
import subprocess
import os
import sys
import code_supervisor
assert Path(code_supervisor.__file__).is_relative_to(Path(sys.prefix)), code_supervisor.__file__
for name in ('frontend_docs.mjs', 'frontend_quality.mjs', 'typescript_docs.mjs', 'runtime_trace.mjs'):
    assert files('code_supervisor').joinpath(name).is_file(), name
subprocess.run([sys.executable, '-m', 'code_supervisor.cli', '--version'], check=True)
for name in ("call_index", "cleanup", "config_contracts", "cpp_flow", "detect",
             "lifecycle", "lock_order", "resources", "ros_callbacks", "translation",
             "trends", "vendor_audit"):
    assert files("code_supervisor").joinpath(name + ".py").is_file(), name
for name in ("JavaAudit.java", "SpringIndex.java"):
    assert files("code_supervisor.java").joinpath(name).is_file(), name
java_project = Path("java-smoke").resolve()
java_project.mkdir()
(java_project / "Sample.java").write_text("class Sample {}")
subprocess.run([sys.executable, "-m", "code_supervisor.cli", "check", str(java_project), "--auto"], check=True)
draft = Path("draft").resolve()
draft.mkdir()
(draft / "app.py").write_text("raise RuntimeError('must not run')\n")
subprocess.run([sys.executable, "-m", "code_supervisor.cli", "init", str(draft), "--detect"], check=True)
assert "python-docs" in (draft / "supervisor.toml").read_text()
subprocess.run([sys.executable, "-m", "code_supervisor.cli", "vendor-hash", str(draft)], check=True)
project = Path('smoke').resolve()
project.mkdir()
(project / 'bad.py').write_text('def undocumented(value):\n    return value\n')
(project / 'supervisor.toml').write_text('version=1\nchecks=["python-docs"]\n')
done = subprocess.run([sys.executable, '-m', 'code_supervisor.cli', 'check', str(project)])
assert done.returncode == 1, done.returncode
frontend = Path('frontend-smoke').resolve()
frontend.mkdir()
(frontend / 'node_modules').symlink_to(Path(os.environ['FRONTEND_NODE_MODULES']).resolve(), target_is_directory=True)
(frontend / 'package.json').write_text('{"type":"module"}')
(frontend / 'bad.mjs').write_text('export function undocumented(value) { return value; }\n')
(frontend / 'supervisor.toml').write_text('version=1\nchecks=["frontend-docs"]\n')
done = subprocess.run([sys.executable, '-m', 'code_supervisor.cli', 'check', str(frontend), '--run-commands'])
assert done.returncode == 1, done.returncode
(frontend / 'bad.mjs').unlink()
(frontend / 'bad.ts').write_text('export function undocumented(value: string): string { return value; }\n')
done = subprocess.run([sys.executable, '-m', 'code_supervisor.cli', 'check', str(frontend), '--run-commands'])
assert done.returncode == 1, done.returncode
(frontend / 'bad.ts').unlink()
(frontend / 'settings.toml').write_text('[service]\nport=80\n')
(frontend / 'supervisor.toml').write_text('version=1\nsource=["settings.toml"]\nchecks=["parameter-docs"]\n[settings.parameter-docs]\npaths=["settings.toml"]\n')
done = subprocess.run([sys.executable, '-m', 'code_supervisor.cli', 'check', str(frontend), '--run-commands'])
assert done.returncode == 1, done.returncode
(frontend / 'settings.toml').write_text('# 服务配置。\n[service]\n# 监听端口。\nport=80\n')
subprocess.run([sys.executable, '-m', 'code_supervisor.cli', 'check', str(frontend), '--run-commands'], check=True)
print('干净安装、Python/JS/TypeScript/TOML 规则实际执行和失败退出码验证通过')
PY
cp "$release_work"/dist/* "$release_output/"
mkdir -p "$release_output/rebuilt"
cp "$release_work"/rebuilt/* "$release_output/rebuilt/"
cd "$release_output"
sha256sum ./*.whl ./*.tar.gz rebuilt/*.whl > SHA256SUMS
