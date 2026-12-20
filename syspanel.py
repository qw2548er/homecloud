#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HomeCloud 服务器面板（学宝塔）：系统监控、计划任务、在线终端、日志、服务、组件、端口。

零第三方依赖，只用标准库。所有能力都通过 server.py 的管理接口暴露（仅管理员 / 本机令牌）。
当前运行环境是 Android proot Ubuntu：/proc 的 CPU/内存/负载/uptime 可读，温度与网卡流量不可读；
没有 crontab，所以计划任务用自己的线程调度；ss 读不了 netlink，端口页改为常见端口探测。
"""

import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections import deque

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_DIR = os.path.join(os.path.expanduser("~"), ".homecloud")
CRON_FILE = os.path.join(SETTINGS_DIR, "panel_cron.json")

LOG_FILES = [
    ("security.log", "安全日志"),
    ("daemon.log", "守护进程日志"),
    ("server.log", "云盘启动日志"),
    ("tunnel.log", "隧道日志"),
    ("access.log", "访问日志"),
]

COMPONENTS = [
    {"id": "aria2", "bin": "aria2c", "pkg": "aria2", "name": "aria2", "desc": "BT / 磁力离线下载"},
    {"id": "7zip", "bin": "7z", "pkg": "p7zip-full", "name": "7-Zip", "desc": "解压 .7z 压缩包"},
    {"id": "unrar", "bin": "unrar", "pkg": "unrar", "alt": "unrar-free", "name": "unrar", "desc": "解压 .rar 压缩包"},
    {"id": "ffmpeg", "bin": "ffmpeg", "pkg": "ffmpeg", "name": "FFmpeg", "desc": "音视频工具（预留）"},
]

DANGER_PATTERNS = [
    # rm 带任意参数组合（含 --recursive --force）删根目录 / 根目录通配
    r"\brm\s+(?:--?[a-zA-Z-]+\s+)+/\s*(?:\*|\s|$|[;&|])",
    r"\brm\s+.*--no-preserve-root\b",
    r"\bmkfs(\.\w+)?\b",
    r"(?:^|[;&|]\s*|\bsudo\s+)\s*dd\s+if=",
    r"(?:^|[;&|]\s*|\bsudo\s+)\s*(?:shutdown|reboot)\b",
    r":\(\)\s*\{\s*:\|:&\s*\};:",
    r"\bfind\s+/\s+.*-delete\b",
    r">\s*/dev/(?:sd[a-z]|block/|mmcblk)",
    r"\bchmod\s+-R\s+0*000\s+/",
]


def is_dangerous(command):
    """尽力而为的危险命令拦截（管理员仍应谨慎操作）。"""
    text = command if isinstance(command, str) else str(command or "")
    return any(re.search(pat, text) for pat in DANGER_PATTERNS)

_hist = deque(maxlen=120)
_hist_lock = threading.Lock()
_cron_lock = threading.Lock()
_install_lock = threading.Lock()
_install_state = {}
_started = False
_start_lock = threading.Lock()


# ------------------------------------------------------------------ 系统监控

def _read_cpu_times():
    try:
        with open("/proc/stat", "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("cpu "):
                    vals = [int(x) for x in line.split()[1:9]]
                    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
                    total = sum(vals[:8])
                    return total, idle
    except Exception:
        pass
    return None, None


def cpu_percent(interval=0.15):
    t1, i1 = _read_cpu_times()
    if t1 is None:
        return None
    time.sleep(interval)
    t2, i2 = _read_cpu_times()
    if t2 is None or t2 <= t1:
        return None
    dt = t2 - t1
    di = i2 - i1
    if dt <= 0:
        return 0.0
    pct = max(0.0, min(100.0, 100.0 * (1.0 - float(di) / float(dt))))
    return round(pct, 1)


def mem_info():
    info = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                k, _, rest = line.partition(":")
                try:
                    info[k.strip()] = int(rest.strip().split()[0])
                except Exception:
                    pass
    except Exception:
        return None
    total = info.get("MemTotal", 0)
    if not total:
        return None
    avail = info.get("MemAvailable")
    if avail is None:
        avail = info.get("MemFree", 0) + info.get("Buffers", 0) + info.get("Cached", 0)
    used = max(0, total - avail)
    return {"total": total * 1024, "used": used * 1024,
            "percent": round(used * 100.0 / total, 1)}


def disk_info(path="/"):
    try:
        st = os.statvfs(path)
    except Exception:
        return None
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    used = max(0, total - free)
    return {"total": total, "used": used, "free": free,
            "percent": round(used * 100.0 / total, 1) if total else 0,
            "path": path}


def _loadavg():
    try:
        parts = open("/proc/loadavg", "r", encoding="utf-8").read().split()
        return [float(x) for x in parts[:3]]
    except Exception:
        return None


def _uptime():
    try:
        return int(float(open("/proc/uptime", "r", encoding="utf-8").read().split()[0]))
    except Exception:
        return None


def _proc_count():
    try:
        return sum(1 for p in os.listdir("/proc") if p.isdigit())
    except Exception:
        return 0


def cpu_freq_mhz():
    """当前 CPU 频率（平均，MHz）；proot 下读不到真实使用率时至少还能看频率。"""
    vals = []
    try:
        base = "/sys/devices/system/cpu"
        for name in os.listdir(base):
            if not name.startswith("cpu") or not name[3:].isdigit():
                continue
            try:
                with open(os.path.join(base, name, "cpufreq", "scaling_cur_freq"), "r") as f:
                    vals.append(int(f.read().strip()))
            except Exception:
                pass
    except Exception:
        return None
    if not vals:
        return None
    return int(sum(vals) / len(vals) / 1000)


def monitor_snapshot():
    cpu = cpu_percent()
    mem = mem_info()
    disk = disk_info("/")
    with _hist_lock:
        hist = list(_hist)
    return {
        "cpu": cpu,
        "mem": mem,
        "disk": disk,
        "load": _loadavg(),
        "uptime": _uptime(),
        "processes": _proc_count(),
        "history": hist,
        "cpu_freq_mhz": cpu_freq_mhz(),
        "cpus": os.cpu_count(),
        "python": platform.python_version(),
        "node": bool(shutil.which("node")),
        "notes": {
            "temp": "当前环境（proot）读不到温度",
            "net": "当前环境读不到网卡流量",
            "cpu": "proot 环境里 CPU 使用率可能是一成不变的 0，仅供参考",
        },
        "sampled_at": int(time.time()),
    }


def _sample_loop():
    while True:
        try:
            cpu = cpu_percent(0.25)
            mem = mem_info()
            with _hist_lock:
                _hist.append({"t": int(time.time()), "cpu": cpu,
                              "mem": mem["percent"] if mem else None})
        except Exception:
            pass
        time.sleep(30)


# ------------------------------------------------------------------ 计划任务

def _tail(text, limit=4000):
    text = text if isinstance(text, str) else str(text or "")
    return text[-limit:]


def _run_shell(command, timeout, cwd=None):
    """独立进程组跑 bash；超时把整组子进程杀掉，避免留下孤儿进程。"""
    proc = subprocess.Popen(
        ["bash", "-c", command or ""], cwd=cwd or APP_DIR,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, (out or "") + (err or ""), False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            out, err = proc.communicate(timeout=5)
        except Exception:
            out, err = "", ""
        return -1, (out or "") + (err or ""), True


def _load_cron():
    try:
        with open(CRON_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except Exception:
        # 文件坏了先留个副本，避免下一次保存把原内容彻底覆盖
        try:
            if os.path.isfile(CRON_FILE):
                shutil.copyfile(CRON_FILE, CRON_FILE + ".corrupt-" + str(int(time.time())))
        except Exception:
            pass
        return []


def _save_cron(tasks):
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    tmp = CRON_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(tasks, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CRON_FILE)


def _public_task(t):
    return {
        "id": t.get("id"),
        "name": t.get("name") or "未命名任务",
        "command": t.get("command") or "",
        "schedule_type": t.get("schedule_type") or "interval",
        "interval_minutes": int(t.get("interval_minutes") or 60),
        "daily_at": t.get("daily_at") or "03:00",
        "enabled": bool(t.get("enabled")),
        "created_at": int(t.get("created_at") or 0),
        "last_run": int(t.get("last_run") or 0),
        "last_code": t.get("last_code"),
        "last_output": t.get("last_output") or "",
        "last_ms": int(t.get("last_ms") or 0),
        "running": bool(t.get("running")),
    }


def list_cron():
    with _cron_lock:
        tasks = _load_cron()
    return [_public_task(t) for t in tasks]


def _normalize_task_fields(data):
    out = {}
    if "name" in data:
        out["name"] = (str(data.get("name") or "").strip() or "未命名任务")[:60]
    if "command" in data:
        cmd = str(data.get("command") or "").strip()
        if not cmd:
            raise ValueError("命令不能为空")
        out["command"] = cmd[:4000]
    if "schedule_type" in data:
        stype = str(data.get("schedule_type") or "interval")
        if stype not in ("interval", "daily"):
            raise ValueError("调度类型不合法")
        out["schedule_type"] = stype
    if "interval_minutes" in data:
        try:
            out["interval_minutes"] = max(1, min(60 * 24 * 30, int(data.get("interval_minutes") or 60)))
        except (TypeError, ValueError):
            raise ValueError("间隔分钟数不合法")
    if "daily_at" in data:
        val = str(data.get("daily_at") or "").strip()
        m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", val)
        if not m:
            raise ValueError("时间格式要像 03:00")
        out["daily_at"] = "%02d:%02d" % (int(m.group(1)), int(m.group(2)))
    if "enabled" in data:
        out["enabled"] = bool(data.get("enabled"))
    return out


def create_cron(data):
    if not str(data.get("command") or "").strip():
        raise ValueError("命令不能为空")
    fields = _normalize_task_fields(data)
    task = {
        "id": uuid.uuid4().hex[:8],
        "name": fields.get("name") or "未命名任务",
        "command": fields["command"],
        "schedule_type": fields.get("schedule_type") or "interval",
        "interval_minutes": fields.get("interval_minutes") or 60,
        "daily_at": fields.get("daily_at") or "03:00",
        "enabled": fields.get("enabled", True),
        "created_at": int(time.time()),
        "last_run": 0, "last_code": None, "last_output": "", "last_ms": 0, "running": False,
    }
    with _cron_lock:
        tasks = _load_cron()
        if len(tasks) >= 100:
            raise ValueError("计划任务最多 100 个")
        tasks.append(task)
        _save_cron(tasks)
    return _public_task(task)


def update_cron(task_id, data):
    fields = _normalize_task_fields({k: v for k, v in (data or {}).items() if k != "id"})
    with _cron_lock:
        tasks = _load_cron()
        for t in tasks:
            if t.get("id") == task_id:
                t.update(fields)
                _save_cron(tasks)
                return _public_task(t)
    raise ValueError("任务不存在")


def set_cron_enabled(task_id, enabled):
    with _cron_lock:
        tasks = _load_cron()
        for t in tasks:
            if t.get("id") == task_id:
                t["enabled"] = bool(enabled)
                _save_cron(tasks)
                return _public_task(t)
    raise ValueError("任务不存在")


def delete_cron(task_id):
    with _cron_lock:
        tasks = _load_cron()
        keep = [t for t in tasks if t.get("id") != task_id]
        if len(keep) == len(tasks):
            raise ValueError("任务不存在")
        _save_cron(keep)


def _run_cron_task(task_id, command):
    start = time.time()
    code, out = -1, ""
    try:
        code, out, timed_out = _run_shell(command or "", 600)
        if timed_out:
            out = (out + ("\n" if out else "") + "命令超时（超过 600 秒）")
    except Exception as e:
        out = "运行失败：%s" % e
    ms = int((time.time() - start) * 1000)
    with _cron_lock:
        tasks = _load_cron()
        t = next((x for x in tasks if x.get("id") == task_id), None)
        if t is not None:
            t["running"] = False
            t["last_run"] = int(time.time())
            t["last_code"] = code
            t["last_ms"] = ms
            t["last_output"] = _tail(out, 4000)
            _save_cron(tasks)


def run_cron(task_id, wait=False):
    # 先在锁里占住 running，再起线程：避免手动运行和定时调度同时通过检查
    with _cron_lock:
        tasks = _load_cron()
        task = next((t for t in tasks if t.get("id") == task_id), None)
        if task is None:
            raise ValueError("任务不存在")
        if task.get("running"):
            raise ValueError("任务正在运行")
        task["running"] = True
        command = task.get("command") or ""
        _save_cron(tasks)
    if wait:
        _run_cron_task(task_id, command)
    else:
        threading.Thread(target=_run_cron_task, args=(task_id, command), daemon=True).start()


def _cron_due(task, now):
    if not task.get("enabled") or task.get("running"):
        return False
    if task.get("schedule_type") == "daily":
        try:
            hh, mm = [int(x) for x in (task.get("daily_at") or "03:00").split(":")]
        except Exception:
            return False
        lt = time.localtime(now)
        today_at = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))
        return now >= today_at and int(task.get("last_run") or 0) < int(today_at)
    interval = max(1, int(task.get("interval_minutes") or 60)) * 60
    base = int(task.get("last_run") or 0) or int(task.get("created_at") or 0)
    return now - base >= interval


def _cron_loop():
    while True:
        try:
            now = time.time()
            with _cron_lock:
                tasks = _load_cron()
            for t in tasks:
                if _cron_due(t, now):
                    try:
                        run_cron(t.get("id"))
                    except Exception:
                        pass
        except Exception:
            pass
        time.sleep(20)


# ------------------------------------------------------------------ 终端

def run_terminal(command, timeout=20):
    cmd = str(command or "").strip()
    if not cmd:
        raise ValueError("请输入命令")
    if is_dangerous(cmd):
        raise ValueError("这个命令太危险，已被拦下")
    try:
        timeout = max(2, min(30, int(timeout)))
    except (TypeError, ValueError):
        timeout = 20
    start = time.time()
    try:
        code, out, timed_out = _run_shell(cmd, timeout)
    except Exception as e:
        raise ValueError("执行失败：%s" % e)
    if timed_out:
        code = -1
        out = (out + ("\n" if out else "") + "命令超时（超过 %d 秒）" % timeout)
    return {"code": code, "output": _tail(out, 20000),
            "ms": int((time.time() - start) * 1000), "timed_out": timed_out}


# ------------------------------------------------------------------ 日志

def list_logs():
    out = []
    for name, label in LOG_FILES:
        p = os.path.join(SETTINGS_DIR, name)
        item = {"name": name, "label": label, "exists": False, "size": 0, "mtime": 0}
        try:
            st = os.stat(p)
            item.update({"exists": True, "size": st.st_size, "mtime": int(st.st_mtime)})
        except OSError:
            pass
        out.append(item)
    return out


def read_log(name, tail=200):
    allowed = [n for n, _ in LOG_FILES]
    if name not in allowed:
        raise ValueError("日志文件不允许")
    p = os.path.join(SETTINGS_DIR, name)
    if not os.path.isfile(p):
        raise ValueError("日志文件不存在")
    try:
        tail = max(1, min(2000, int(tail)))
    except (TypeError, ValueError):
        tail = 200
    size = os.path.getsize(p)
    # 按每行最多 1KB 估一个足够大的尾部窗口，单行很长的 JSON 日志也不会少返回行
    read_bytes = min(max(tail * 1024, 64 * 1024), 2 * 1024 * 1024, size)
    with open(p, "rb") as f:
        f.seek(max(0, size - read_bytes))
        data = f.read()
    lines = data.decode("utf-8", "replace").splitlines()
    return {"name": name, "size": size, "lines": lines[-tail:], "truncated": size > read_bytes}


# ------------------------------------------------------------------ 服务辅助

def daemon_pid():
    try:
        pid = int(open(os.path.join(SETTINGS_DIR, "daemon.pid"), "r", encoding="utf-8").read().strip())
        if pid <= 0:
            return 0
        os.kill(pid, 0)
        return pid
    except Exception:
        return 0


def start_daemon():
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    log = open(os.path.join(SETTINGS_DIR, "daemon.log"), "ab")
    subprocess.Popen([sys.executable, os.path.join(APP_DIR, "scripts", "daemon.py")],
                     cwd=APP_DIR, stdout=log, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, start_new_session=True)


def stop_daemon():
    pid = daemon_pid()
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    return pid


def schedule_self_exit(delay=0.6):
    def _run():
        time.sleep(delay)
        try:
            os.kill(os.getpid(), signal.SIGTERM)
        except Exception:
            os._exit(0)
    threading.Thread(target=_run, daemon=True).start()


def spawn_restart_helper(port, root, autostart):
    """没有守护进程时，用一个脱离的 python 小助手在服务退出后把它重新拉起来。"""
    server_py = os.path.join(APP_DIR, "server.py")
    daemon_py = os.path.join(APP_DIR, "scripts", "daemon.py")
    daemon_log = os.path.join(SETTINGS_DIR, "daemon.log")
    server_log = os.path.join(SETTINGS_DIR, "server.log")
    code = (
        "import subprocess, sys, time\n"
        "time.sleep(3)\n"
        "if %r:\n"
        "    subprocess.Popen([sys.executable, %r], cwd=%r, stdout=open(%r, 'ab'),"
        " stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)\n"
        "else:\n"
        "    args = [sys.executable, %r, '--port', %r]\n"
        "    if %r:\n"
        "        args += ['--root', %r]\n"
        "    subprocess.Popen(args, cwd=%r, stdout=open(%r, 'ab'),"
        " stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)\n"
    ) % (bool(autostart), daemon_py, APP_DIR, daemon_log,
         server_py, str(int(port)), str(root or ""), str(root or ""), APP_DIR, server_log)
    subprocess.Popen([sys.executable, "-c", code], cwd=APP_DIR,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     stdin=subprocess.DEVNULL, start_new_session=True)


# ------------------------------------------------------------------ 组件

def _component_state(comp):
    path = shutil.which(comp["bin"])
    version = ""
    if path:
        args = {
            "aria2": [path, "--version"],
            "7zip": [path],
            "unrar": [path, "--version"],
            "ffmpeg": [path, "-version"],
        }.get(comp["id"], [path, "--version"])
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=3)
            text = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            picked = ""
            for ln in lines:
                if "Command Line Error" in ln or ln.startswith("Usage:"):
                    continue
                if any(k in ln for k in ("version", "Version", "7-Zip", "unrar", "aria2")):
                    picked = ln
                    break
            version = (picked or (lines[0] if lines else ""))[:80]
        except Exception:
            version = ""
    with _install_lock:
        st = dict(_install_state.get(comp["id"]) or {})
    return {
        "id": comp["id"], "name": comp["name"], "desc": comp["desc"],
        "bin": comp["bin"], "pkg": comp["pkg"],
        "installed": bool(path), "path": path or "", "version": version,
        "installing": bool(st.get("running")),
        "install_output": st.get("output") or "",
        "install_ok": st.get("ok"),
    }


def list_components():
    return [_component_state(c) for c in COMPONENTS]


def install_component(name):
    comp = next((c for c in COMPONENTS if c["id"] == name or c["name"] == name), None)
    if not comp:
        raise ValueError("组件不存在")
    if shutil.which(comp["bin"]):
        return {"already": True}
    if not shutil.which("apt-get"):
        raise ValueError("当前系统没有 apt-get，无法一键安装")
    with _install_lock:
        if any(v.get("running") for v in _install_state.values()):
            raise ValueError("已有组件正在安装")
        _install_state[comp["id"]] = {"running": True, "ok": None,
                                      "output": "准备安装 %s…" % comp["pkg"],
                                      "started": int(time.time())}

    pkgs = [comp["pkg"]]
    if comp.get("alt"):
        pkgs.append(comp["alt"])

    def _worker():
        output = ""
        ok = False
        env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")

        def run_apt(args, limit=300):
            proc = subprocess.run(["apt-get"] + args, capture_output=True, text=True,
                                  timeout=limit, env=env)
            return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

        try:
            for pkg in pkgs:
                code, text = run_apt(["install", "-y", "-qq", pkg])
                output += "\n$ apt-get install %s\n%s" % (pkg, text)
                if code == 0 and shutil.which(comp["bin"]):
                    ok = True
                    break
            if not ok:
                code, text = run_apt(["update", "-qq"], 180)
                output += "\n$ apt-get update\n" + text
                for pkg in pkgs:
                    code, text = run_apt(["install", "-y", "-qq", pkg])
                    output += "\n$ apt-get install %s\n%s" % (pkg, text)
                    if code == 0 and shutil.which(comp["bin"]):
                        ok = True
                        break
        except Exception as e:
            output += "\n安装失败：%s" % e
            ok = False
        with _install_lock:
            _install_state[comp["id"]] = {"running": False, "ok": ok,
                                          "output": _tail(output, 4000),
                                          "started": int(time.time())}

    threading.Thread(target=_worker, daemon=True).start()
    return {"started": True}


# ------------------------------------------------------------------ 端口

def _probe(port, timeout=0.4):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def _engine_port():
    url = os.environ.get("DSH_WEB_URL") or os.environ.get("DSH_URL") or ""
    m = re.search(r":(\d+)(?:/|$)", url)
    if m:
        try:
            p = int(m.group(1))
            if 0 < p < 65536:
                return p
        except ValueError:
            pass
    return 3080


def _pool_port():
    p = os.path.join(os.path.expanduser("~"), ".dsh", "modelscope-pool", "config.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            port = int((json.load(f) or {}).get("port") or 0)
        if 0 < port < 65536:
            return port
    except Exception:
        pass
    return 8901


def list_ports(cloud_port=8899, extra=None):
    known = [
        ("cloud", "云盘网页", int(cloud_port)),
        ("engine", "DSH 引擎", _engine_port()),
        ("pool", "魔搭 Key 池", _pool_port()),
        ("webdav", "WebDAV", int(cloud_port)),
    ]
    out = []
    seen = set()
    for key, label, p in known:
        if p in seen:
            continue
        seen.add(p)
        out.append({"key": key, "label": label, "port": p, "open": _probe(p)})
    if extra:
        try:
            ep = int(extra)
        except (TypeError, ValueError):
            ep = 0
        if 0 < ep <= 65535:
            out.append({"key": "custom", "label": "自定义端口", "port": ep, "open": _probe(ep)})
    return out


# ------------------------------------------------------------------ 启动

def start_background():
    global _started
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_sample_loop, daemon=True).start()
    threading.Thread(target=_cron_loop, daemon=True).start()
