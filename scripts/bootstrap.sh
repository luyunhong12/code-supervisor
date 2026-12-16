#!/usr/bin/env bash
# 在独立工具目录安装，不向业务工程安装依赖；需要联网。
set -euo pipefail
supervisor_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$supervisor_root"
unset PYTHONPATH
language="${1:-all}"
case "$language" in
    python|cpp|java|all|frontend|javascript|typescript|vue|react) ;;
    *) echo "用法：bash scripts/bootstrap.sh [python|cpp|java|all|frontend|javascript|typescript|vue|react]" >&2; exit 2 ;;
esac
runtime="$supervisor_root/.tools/runtimes"
export PATH="$runtime/maven-3.9.9/bin:$runtime/node-26.14.0/bin:$PATH"
if [[ "$language" == java || "$language" == all ]]; then
    javac -version
    if ! command -v mvn >/dev/null; then
        bash scripts/install_runtimes.sh maven
    fi
fi
if [[ "$language" != python && "$language" != java ]]; then
    if ! command -v npm >/dev/null || ! command -v node >/dev/null; then
        bash scripts/install_runtimes.sh node
    fi
fi
python3 -m venv .venv
if [[ "$language" == all ]]; then
    .venv/bin/python -m pip install -r requirements-lock.txt -e '.[quality]' -r requirements-ub.txt
elif [[ "$language" == java ]]; then
    .venv/bin/python -m pip install -c requirements-lock.txt -e .
elif [[ "$language" == python ]]; then
    .venv/bin/python -m pip install -c requirements-lock.txt -e '.[python]' -r requirements-ub.txt
elif [[ "$language" == cpp ]]; then
    .venv/bin/python -m pip install -c requirements-lock.txt -e '.[cpp]'
else
    .venv/bin/python -m pip install -c requirements-lock.txt -e '.[frontend]'
fi
mkdir -p .tools
if [[ "$language" == cpp || "$language" == all ]]; then
    cp tools/package.json tools/package-lock.json .tools/
    npm ci --prefix .tools --no-audit --no-fund
fi
if [[ "$language" == python || "$language" == all ]]; then
    .venv/bin/python - <<'PARSER'
from pathlib import Path
from tree_sitter_language_pack import configure, PackConfig, get_parser
configure(PackConfig(cache_dir=str(Path('.tools/parsers').resolve())))
get_parser('python')
PARSER
fi
if [[ "$language" != python && "$language" != cpp && "$language" != java ]]; then
    npm ci --ignore-scripts --no-audit --no-fund
    npm ci --prefix examples/frontend-demo --ignore-scripts --no-audit --no-fund
    .venv/bin/supervisor doctor --language frontend --project examples/frontend-demo
fi
if [[ "$language" == python || "$language" == cpp || "$language" == java || "$language" == all ]]; then
    .venv/bin/supervisor doctor --language "$language"
fi
