#!/bin/sh
set -eu
cd "$(dirname "$0")"
case "$(uname -s):$(uname -m)" in
    Darwin:arm64) export MACOSX_DEPLOYMENT_TARGET=15.0 ;;
    Linux:x86_64|Linux:aarch64) export QT_API=pyside6 ;;
    *) echo "请在 Apple Silicon macOS 或 Linux x86_64 / ARM64 环境中构建。" >&2; exit 1 ;;
esac
exec uv run --isolated --locked --group build \
    --config-settings-package llama-cpp-python:cmake.define.GGML_NATIVE=OFF \
    python scripts/build_portable.py
