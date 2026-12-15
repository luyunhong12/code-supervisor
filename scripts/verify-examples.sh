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
check_example() {
    local demo="$1" label="$2" code=0
    shift 2
    .venv/bin/supervisor check "$work/$demo" "$@" --run-commands --output "$out/$label" > "$out/$label.log" 2>&1 || code=$?
    printf '%s\t%s\n' "$label" "$code" | tee -a "$out/results.tsv"
    if (( code != 0 )); then
        tail -n 12 "$out/$label.log"
        status=1
    fi
}

for demo in python-demo cpp-demo contracts-demo frontend-demo; do
    mkdir -p "$work/$demo"
    tar -C "examples/$demo" --exclude=node_modules --exclude=.generated --exclude=__pycache__ --exclude=.pytest_cache -cf - . | tar -C "$work/$demo" -xf -
    if [[ "$demo" == contracts-demo ]]; then
        ln -s "$root/node_modules" "$work/$demo/node_modules"
    elif [[ "$demo" == frontend-demo ]]; then
        ln -s "$root/examples/frontend-demo/node_modules" "$work/$demo/node_modules"
    fi
    if [[ "$demo" == python-demo || "$demo" == cpp-demo ]]; then
        check_example "$demo" "$demo" --profile deep --strict-scope
    else
        check_example "$demo" "$demo" --profile deep
        check_example "$demo" "$demo-static" --profile full --strict-scope --config "$root/examples/frontend-static.toml"
    fi
done
.venv/bin/python scripts/verify_example_reports.py "$root/examples" "$work" "$out" || status=2
exit "$status"
