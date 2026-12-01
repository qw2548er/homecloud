#!/usr/bin/env bash
# 我的云盘 · 手机 / Linux / macOS 启动脚本
cd "$(dirname "$0")" || exit 1
PORT="${PORT:-8899}"
if [ -n "$CLOUD_ROOT" ]; then
  exec python3 server.py --port "$PORT" --root "$CLOUD_ROOT" "$@"
else
  exec python3 server.py --port "$PORT" "$@"
fi
