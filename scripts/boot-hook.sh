#!/usr/bin/env bash
# HomeCloud 自启钩子：被 ~/.profile / ~/.bashrc 调用，后台拉起守护进程，不阻塞 shell。
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SETTINGS_DIR="$HOME/.homecloud"
PID_FILE="$SETTINGS_DIR/daemon.pid"
mkdir -p "$SETTINGS_DIR" 2>/dev/null

# 防止 .profile 和 .bashrc 同时触发时拉起两个守护进程
if command -v flock >/dev/null 2>&1; then
  exec 9>"$SETTINGS_DIR/daemon.lock"
  flock -n 9 || exit 0
fi

running=0
if [ -f "$PID_FILE" ]; then
  pid="$(cat "$PID_FILE" 2>/dev/null)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    running=1
  fi
fi

if [ "$running" -eq 0 ] && command -v python3 >/dev/null 2>&1; then
  setsid nohup python3 "$APP_DIR/scripts/daemon.py" >> "$SETTINGS_DIR/daemon.log" 2>&1 < /dev/null &
fi
exit 0
