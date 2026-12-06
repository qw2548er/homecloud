#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""网页服务启停接口自测：
- 未授权时不能停止服务
- 管理员 / 本机令牌可以停止，停止后进程真的退出
只用标准库，本地和 CI 都能跑。
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8897
BASE = "http://127.0.0.1:%d" % PORT
ok_count = 0


def check(name, cond, detail=""):
    global ok_count
    if not cond:
        raise SystemExit("FAIL: " + name + (" · " + str(detail) if detail else ""))
    ok_count += 1
    print("ok  " + name)


def request(path, data=None, headers=None, timeout=10):
    body = json.dumps(data).encode() if data is not None else None
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    r = urllib.request.Request(BASE + path, data=body,
                               method="POST" if body is not None else "GET", headers=h)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return resp.status, resp.read()


def post(path, data, headers=None, timeout=10):
    return request(path, data, headers, timeout)


def ping(timeout=2):
    try:
        return json.loads(urllib.request.urlopen(BASE + "/api/ping", timeout=timeout).read())
    except Exception:
        return None


def main():
    home = tempfile.mkdtemp(prefix="hc-power-home-")
    root = tempfile.mkdtemp(prefix="hc-power-root-")
    env = dict(os.environ, HOME=home)
    proc = subprocess.Popen(
        [sys.executable, os.path.join(APP_DIR, "server.py"),
         "--port", str(PORT), "--root", root],
        cwd=APP_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 20
        p = None
        while time.time() < deadline:
            p = ping()
            if p:
                break
            time.sleep(0.5)
        check("测试服务启动", bool(p))

        # 设置访问密码（第一次设置不需要鉴权）
        post("/api/auth/password", {"action": "set", "password": "pw1234"})
        check("设置访问密码", bool(ping()))

        # 匿名停止：应被拒绝
        try:
            st, _raw = post("/api/system/stop", {}, timeout=5)
            check("匿名不能停止服务", False, "%d" % st)
        except urllib.error.HTTPError as e:
            check("匿名不能停止服务", e.code in (401, 403), e.code)

        # 本机令牌停止：应成功，进程退出
        token = ""
        try:
            with open(os.path.join(home, ".homecloud", "settings.json"), encoding="utf-8") as f:
                token = ((json.load(f).get("auth") or {}).get("local_token") or "")
        except Exception:
            pass
        check("读到本机令牌", bool(token))
        st, raw = post("/api/system/stop", {}, headers={"X-HC-Local": token}, timeout=5)
        check("本机令牌停止服务", st == 200 and b"stopped" in raw)

        try:
            proc.wait(timeout=10)
            exited = True
        except subprocess.TimeoutExpired:
            exited = False
        check("服务进程已退出", exited)
        check("服务已不可访问", not ping())

        print("\n全部通过（%d 项）" % ok_count)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
