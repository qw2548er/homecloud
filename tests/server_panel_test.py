#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""服务器面板自测：监控 / 终端 / 计划任务 / 日志 / 服务 / 组件 / 端口 与鉴权。"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
import syspanel  # noqa: E402

PORT = 8896
BASE = "http://127.0.0.1:%d" % PORT
ok_count = 0


def check(name, cond, detail=""):
    global ok_count
    if not cond:
        raise SystemExit("FAIL: " + name + (" · " + str(detail) if detail else ""))
    ok_count += 1
    print("ok  " + name)


def jreq(path, obj=None, headers=None, timeout=20):
    body = json.dumps(obj).encode() if obj is not None else None
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(BASE + path, data=body,
                                 method="POST" if body is not None else "GET", headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    home = tempfile.mkdtemp(prefix="hc-panel-home-")
    root = tempfile.mkdtemp(prefix="hc-panel-root-")
    os.makedirs(os.path.join(home, ".homecloud"), exist_ok=True)
    with open(os.path.join(home, ".homecloud", "security.log"), "w", encoding="utf-8") as f:
        f.write("line-one\nline-two-secret\n")
    env = dict(os.environ, HOME=home)
    proc = subprocess.Popen(
        [sys.executable, os.path.join(APP_DIR, "server.py"), "--port", str(PORT), "--root", root],
        cwd=APP_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 20
        ready = False
        while time.time() < deadline:
            try:
                jreq("/api/ping")
                ready = True
                break
            except Exception:
                time.sleep(0.5)
        check("服务启动", ready)

        mon = jreq("/api/server/monitor").get("monitor", {})
        check("监控数据", (mon.get("cpu") is None or isinstance(mon.get("cpu"), (int, float)))
              and bool(mon.get("mem")), mon)
        check("监控磁盘", bool(mon.get("disk")) and mon["disk"]["total"] > 0)
        check("监控历史", isinstance(mon.get("history"), list))

        t = jreq("/api/server/terminal", {"command": "echo hello-sv"})
        check("终端执行", t.get("ok") is True and "hello-sv" in (t.get("output") or "") and t.get("code") == 0, t)
        t_to = jreq("/api/server/terminal",
                    {"command": "sh -c 'echo start; sleep 60 # hc-panel-timeout'", "timeout": 2})
        check("终端超时返回", t_to.get("code") == -1 and "超时" in (t_to.get("output") or "")
              and t_to.get("timed_out") is True, t_to)
        time.sleep(0.4)
        leaked = []
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    raw = open("/proc/%s/cmdline" % pid, "rb").read().decode("utf-8", "ignore")
                    if "hc-panel-timeout" in raw:
                        leaked.append(pid)
                except OSError:
                    pass
        check("超时后子进程被清理", not leaked, leaked)
        check("危险命令识别", all(syspanel.is_dangerous(x) for x in (
            "rm -rf /", "rm -r -f /", "rm -fr /*", "rm --recursive --force /",
            "mkfs.ext4 /dev/block/x", "dd if=/dev/zero of=/dev/null",
            "shutdown -h now", ":(){ :|:& };:")))
        check("普通命令不误伤", not syspanel.is_dangerous("rm -rf ./build")
              and not syspanel.is_dangerous("echo shutdown now"))
        try:
            jreq("/api/server/terminal", {"command": "dd if=/dev/zero of=/dev/null"})
            check("危险命令拦截", False)
        except urllib.error.HTTPError as e:
            check("危险命令拦截", e.code == 400)

        task = jreq("/api/server/cron", {"action": "create", "name": "自测任务",
                                         "command": "echo cron-ok", "schedule_type": "interval",
                                         "interval_minutes": 60, "enabled": False}).get("task", {})
        check("创建计划任务", bool(task.get("id")), task)
        tid = task.get("id")
        jreq("/api/server/cron", {"action": "run", "id": tid})
        done = False
        for _ in range(20):
            time.sleep(0.4)
            tasks = jreq("/api/server/cron").get("tasks", [])
            cur = next((x for x in tasks if x.get("id") == tid), {})
            if "cron-ok" in (cur.get("last_output") or ""):
                done = True
                break
        check("计划任务运行并记录输出", done, tasks)
        jreq("/api/server/cron", {"action": "delete", "id": tid})
        check("删除计划任务", not any(x.get("id") == tid for x in jreq("/api/server/cron").get("tasks", [])))

        due_now = int(time.time())
        check("间隔任务到期判定",
              syspanel._cron_due({"enabled": True, "schedule_type": "interval", "interval_minutes": 5,
                                  "created_at": due_now - 301, "last_run": 0, "running": False}, due_now)
              and not syspanel._cron_due({"enabled": True, "schedule_type": "interval", "interval_minutes": 5,
                                          "created_at": due_now - 60, "last_run": 0, "running": False}, due_now))
        lt = time.localtime(due_now)
        noon = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, 0, 0, -1)))
        check("每日任务到期判定",
              syspanel._cron_due({"enabled": True, "schedule_type": "daily", "daily_at": "12:00",
                                  "last_run": 0, "running": False}, noon + 5)
              and not syspanel._cron_due({"enabled": True, "schedule_type": "daily", "daily_at": "12:00",
                                          "last_run": noon, "running": False}, noon + 5))
        task2 = jreq("/api/server/cron", {"action": "create", "name": "并发测试",
                                          "command": "sleep 1; echo twice", "schedule_type": "interval",
                                          "interval_minutes": 60, "enabled": False}).get("task", {})
        t2id = task2.get("id")
        jreq("/api/server/cron", {"action": "run", "id": t2id})
        try:
            jreq("/api/server/cron", {"action": "run", "id": t2id})
            check("计划任务防并发", False)
        except urllib.error.HTTPError as e:
            check("计划任务防并发", e.code == 400)
        cur2 = {}
        for _ in range(30):
            time.sleep(0.3)
            cur2 = next((x for x in jreq("/api/server/cron").get("tasks", []) if x.get("id") == t2id), {})
            if cur2 and not cur2.get("running"):
                break
        check("并发任务正常收尾", "twice" in (cur2.get("last_output") or ""), cur2)
        jreq("/api/server/cron", {"action": "delete", "id": t2id})

        logs = jreq("/api/server/logs").get("logs", [])
        check("日志列表", any(x.get("name") == "security.log" and x.get("exists") for x in logs), logs)
        lg = jreq("/api/server/log?file=security.log&tail=50").get("log", {})
        check("日志读取", "line-two-secret" in "\n".join(lg.get("lines") or []))
        try:
            jreq("/api/server/log?file=../settings.json")
            check("日志路径限制", False)
        except urllib.error.HTTPError as e:
            check("日志路径限制", e.code == 400)
        with open(os.path.join(home, ".homecloud", "security.log"), "a", encoding="utf-8") as f:
            for i in range(180):
                f.write("row%03d-" % i + "a" * 600 + "\n")
        lg2 = jreq("/api/server/log?file=security.log&tail=150").get("log", {})
        lines2 = lg2.get("lines") or []
        check("长日志尾行完整", len(lines2) == 150 and lines2[-1].startswith("row179-"),
              (len(lines2), (lines2[-1] if lines2 else "")[:20]))

        sv = jreq("/api/server/services").get("services", {})
        check("服务状态", sv.get("cloud", {}).get("running") is True and "daemon" in sv and "tunnel" in sv, sv)

        comps = jreq("/api/server/components").get("components", [])
        check("组件列表", any(c.get("id") == "aria2" for c in comps), comps)

        ports = jreq("/api/server/ports").get("ports", [])
        check("端口探测", any(p.get("port") == PORT and p.get("open") for p in ports), ports)

        jreq("/api/server/service", {"action": "autostart_on"})
        daemon_up = False
        svc = {}
        for _ in range(15):
            time.sleep(0.4)
            svc = jreq("/api/server/services").get("services", {})
            if (svc.get("daemon") or {}).get("running"):
                daemon_up = True
                break
        check("开自启会拉起守护进程", daemon_up, svc)
        jreq("/api/server/service", {"action": "autostart_off"})

        jreq("/api/auth/password", {"action": "set", "password": "pw1234"})
        try:
            jreq("/api/server/monitor")
            check("未登录被拒", False)
        except urllib.error.HTTPError as e:
            check("未登录被拒", e.code in (401, 403), e.code)
        token = ""
        try:
            with open(os.path.join(home, ".homecloud", "settings.json"), encoding="utf-8") as f:
                token = ((json.load(f).get("auth") or {}).get("local_token") or "")
        except Exception:
            pass
        ok = jreq("/api/server/monitor", headers={"X-HC-Local": token}).get("ok") is True if token else False
        check("本机令牌可用", ok)

        print("\n全部通过（%d 项）" % ok_count)
    finally:
        try:
            with open(os.path.join(home, ".homecloud", "daemon.pid"), encoding="utf-8") as f:
                os.kill(int(f.read().strip()), signal.SIGTERM)
        except Exception:
            pass
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
