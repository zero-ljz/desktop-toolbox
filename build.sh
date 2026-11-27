#!/bin/sh
set -eu
cd "$(dirname "$0")"
# Target the Apple Silicon baseline even when building on a newer chip.
export MACOSX_DEPLOYMENT_TARGET=15.0
exec uv run --isolated --locked --group build \
    --config-settings-package llama-cpp-python:cmake.define.GGML_NATIVE=OFF \
    python scripts/build_portable.py
