#!/usr/bin/env bash
# 在临时副本中逐个执行示例的 deep 配置，一项失败时仍保留其他项目证据。
set -euo pipefail
unset PYTHONPATH
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
mkdir -p .generated/examples
out="$(mktemp -d "$root/.generated/examples/run-XXXXXXXX")"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
printf '本轮报告目录 %s\n' "$out"
status=0
for demo in python-demo cpp-demo contracts-demo frontend-demo; do
    mkdir -p "$work/$demo"
    tar -C "examples/$demo" --exclude=node_modules --exclude=.generated --exclude=__pycache__ --exclude=.pytest_cache -cf - . | tar -C "$work/$demo" -xf -
    if [[ "$demo" == contracts-demo ]]; then
        ln -s "$root/node_modules" "$work/$demo/node_modules"
    elif [[ "$demo" == frontend-demo ]]; then
        ln -s "$root/examples/frontend-demo/node_modules" "$work/$demo/node_modules"
    fi
    scope=()
    if [[ "$demo" == python-demo || "$demo" == cpp-demo ]]; then
        scope=(--strict-scope)
    fi
    code=0
    .venv/bin/supervisor check "$work/$demo" --profile deep "${scope[@]}" --run-commands --output "$out/$demo" > "$out/$demo.log" 2>&1 || code=$?
    printf '%s\t%s\n' "$demo" "$code" | tee -a "$out/results.tsv"
    if (( code != 0 )); then
        tail -n 12 "$out/$demo.log"
        status=1
    fi
done
exit "$status"
