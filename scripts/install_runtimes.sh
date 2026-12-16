#!/usr/bin/env bash
# 安装仓库专用运行工具。只使用校验过的压缩包，不修改系统 PATH。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
mode="${1:-all}"
case "$mode" in
    all|maven|node) ;;
    *) echo "用法：bash scripts/install_runtimes.sh [all|maven|node]" >&2; exit 2 ;;
esac
mkdir -p .tools/runtimes
stage="$(mktemp -d .tools/runtimes/.install-XXXXXXXX)"
trap 'rm -rf -- "$stage"' EXIT

install_archive() {
    local name="$1" url="$2" checksum="$3" source="$4" probe="$5"
    local target=".tools/runtimes/$name"
    if [[ -x "$target/bin/$probe" ]]; then
        "$target/bin/$probe" --version
        return
    fi
    if [[ -e "$target" || -L "$target" ]]; then
        echo "安装位置异常，请检查 $target" >&2
        exit 1
    fi
    if [[ -n "$source" ]]; then
        cp -- "$source" "$stage/archive"
    else
        curl --fail --location --proto '=https' --retry 2 --output "$stage/archive" "$url"
    fi
    if [[ ${#checksum} == 128 ]]; then
        printf '%s  %s\n' "$checksum" "$stage/archive" | sha512sum --check
    else
        printf '%s  %s\n' "$checksum" "$stage/archive" | sha256sum --check
    fi
    mkdir "$stage/$name"
    tar --extract --file="$stage/archive" --directory="$stage/$name" --strip-components=1 --no-same-owner
    "$stage/$name/bin/$probe" --version
    mv -T "$stage/$name" "$target"
}

if [[ "$mode" != node ]]; then
    javac -version
    install_archive maven-3.9.9 \
        https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/3.9.9/apache-maven-3.9.9-bin.tar.gz \
        a555254d6b53d267965a3404ecb14e53c3827c09c3b94b5678835887ab404556bfaf78dcfe03ba76fa2508649dca8531c74bca4d5846513522404d48e8c4ac8b \
        "${SUPERVISOR_MAVEN_ARCHIVE:-}" mvn
fi
if [[ "$mode" != maven ]]; then
    if [[ "$(uname -sm)" != "Linux x86_64" ]]; then
        echo "内置 Node 压缩包只支持 Linux x86_64，请在 PATH 提供兼容的 Node 和 npm" >&2
        exit 1
    fi
    install_archive node-26.14.0 \
        https://nodejs.org/dist/v26.14.0/node-v26.14.0-linux-x64.tar.xz \
        9d71dc178e15eb59247e7acfc863b1ad501d0c8feffbec81ff775d43cfb0e8f1 \
        "${SUPERVISOR_NODE_ARCHIVE:-}" node
fi
