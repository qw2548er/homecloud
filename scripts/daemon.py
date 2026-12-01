#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HomeCloud 守护进程：云盘服务挂了就自动拉起来。

由 scripts/boot-hook.sh（登录 shell 自启钩子）或网页「系统设置 → 开机自启」启动。
读取 ~/.homecloud/settings.json 里的 root / port / autostart。
"""
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_DIR = os.path.join(os.path.expanduser("~"), ".homecloud")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")
PID_FILE = os.path.join(SETTINGS_DIR, "daemon.pid")
LOG_FILE = os.path.join(SETTINGS_DIR, "daemon.log")


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load_settings():
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def ping(port):
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/api/ping" % port, timeout=3)
        return True
    except Exception:
        return False


def exit_clean(*_args):
    try:
        os.remove(PID_FILE)
    except OSError:
        pass
    sys.exit(0)


def main():
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    if os.path.exists(PID_FILE):
        try:
            old = int(open(PID_FILE, "r", encoding="utf-8").read().strip())
            os.kill(old, 0)
            print("daemon already running: %s" % old)
            return
        except Exception:
            pass
    with open(PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    signal.signal(signal.SIGTERM, exit_clean)
    signal.signal(signal.SIGINT, exit_clean)
    log("daemon start pid=%d" % os.getpid())
    while True:
        settings = load_settings()
        if not settings.get("autostart", False):
            log("autostart disabled, daemon exit")
            exit_clean()
        port = int(settings.get("port") or 8899)
        root = settings.get("root") or ""
        if not ping(port):
            cmd = [sys.executable, os.path.join(APP_DIR, "server.py"), "--port", str(port)]
            if root:
                cmd += ["--root", root]
            log("server down, restarting: " + " ".join(cmd))
            try:
                with open(LOG_FILE, "ab") as out:
                    subprocess.Popen(cmd, cwd=APP_DIR, stdout=out, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, start_new_session=True)
            except Exception as e:
                log("restart failed: %r" % (e,))
        time.sleep(10)


if __name__ == "__main__":
    main()
