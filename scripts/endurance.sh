#!/usr/bin/env bash
# 独立的用户服务，固定启动版本。所有模式均不调用 AI。
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
base="$PWD/.generated/endurance"
unit="code-supervisor-endurance"
case "${1:-}" in
    start|smoke)
        tsan=0
        if [[ $# == 2 && $2 == --tsan ]]; then tsan=1; elif [[ $# != 1 ]]; then exit 2; fi
        if systemctl --user is-active --quiet "$unit"; then echo "已有任务在运行"; exit 2; fi
        mkdir -p "$base"
        run="$(mktemp -d "$base/$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")"
        revision="$(git rev-parse HEAD)"
        printf '%s\n' "$revision" > "$run/revision"
        mkdir "$run/source"
        git archive "$revision" | tar -xf - -C "$run/source"
        for path in .tools .venv node_modules examples/frontend-demo/node_modules examples/twin-demo/node_modules; do
            if [[ -d "$PWD/$path" ]]; then
                ln -s "$PWD/$path" "$run/source/$path"
            fi
        done
        cp scripts/endurance.py "$run/driver.py"
        limit=25h
        if [[ $1 == smoke ]]; then limit=45min; fi
        systemd-run --user --collect --unit="$unit" --working-directory="$run/source" \
            --property="RuntimeMaxSec=$limit" --property=TimeoutStopSec=45s \
            --property=KillMode=control-group --property=UMask=0077 --property=Nice=5 \
            --setenv="PYTHONPATH=$run/source/src" --setenv=PYTHONDONTWRITEBYTECODE=1 \
            --setenv="PATH=$run/source/.tools/runtimes/node-26.14.0/bin:$run/source/.tools/runtimes/maven-3.9.9/bin:$HOME/.local/bin:$PATH" \
            --setenv="FRONTEND_NODE_MODULES=$run/source/examples/frontend-demo/node_modules" \
            --setenv=PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 --setenv="ENDURANCE_TSAN=$tsan" \
            "$PWD/.venv/bin/python" -u "$run/driver.py" "$run" "$1"
        printf '%s\n' "$run" > "$base/latest"
        printf '报告目录 %s\n' "$run"
        ;;
    status)
        state="$(systemctl --user is-active "$unit" || true)"
        echo "$state"
        run="$(cat "$base/latest")"
        echo "$run"
        if [[ -s "$run/summary.md" ]]; then
            cat "$run/summary.md"
            if [[ $state != active ]] && grep -q '^# 运行中' "$run/summary.md"; then
                echo "服务已退出且没有最终报告，本次未完成。"
                exit 2
            fi
        else
            journalctl --user -u "$unit" -n 12 --no-pager
            exit 2
        fi
        ;;
    stop) systemctl --user stop "$unit" ;;
    *) echo "用法：bash scripts/endurance.sh smoke|start [--tsan] 或 status|stop"; exit 2 ;;
esac
