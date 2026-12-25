#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""我的云盘 HomeCloud —— 零依赖的家庭局域网网盘

手机或电脑当存储，同一个 WiFi 下的任意设备用浏览器访问，
界面按电脑版网盘客户端设计。

启动示例：
  python3 server.py                      # 默认：手机上是 /sdcard/我的云盘，电脑上是 ./storage
  python3 server.py --root /sdcard/我的云盘 --port 8899
  python3 server.py --root "D:\\云盘" --password 1234 --name 家庭云盘

只用 Python 标准库，Python 3.8+ 即可运行。
"""

import argparse
import base64
import datetime
import hashlib
import hmac
import html
import io
import json
import mimetypes
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tasks import TaskCenter
import syspanel

try:
    from PIL import Image, ImageOps
except Exception:
    Image = None
    ImageOps = None

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")

# 手机备份引擎（tools/backup.py，纯标准库，可独立测试）
sys.path.insert(0, os.path.join(APP_DIR, "tools"))
try:
    import backup as backup_engine
except Exception:  # pragma: no cover - 引擎缺失时备份功能降级
    backup_engine = None
TRASH = ".trash"
SHARES_FILE = ".shares.json"
BSHARES_FILE = ".bshares.json"
GUESTS_FILE = ".guests.json"
FAVORITES_FILE = ".favorites.json"
RECENT_FILE = ".recent.json"
VERSIONS = ".hc-versions"
GUEST_DIR = "访客备份"
TEXT_EXT = {"txt", "md", "markdown", "json", "js", "ts", "jsx", "tsx", "css", "html", "htm",
            "xml", "yml", "yaml", "log", "csv", "ini", "cfg", "conf", "py", "sh", "bat",
            "c", "cpp", "h", "java", "go", "rs", "sql", "toml", "env", "srt", "vtt"}
APPEARANCE_THEMES = {"default", "ocean", "sakura", "nord", "dark", "amber"}
APPEARANCE_DENSITIES = {"normal", "compact"}
CHUNK = 1 << 20
VERSION = "4.8.0"

SETTINGS_DIR = os.path.join(os.path.expanduser("~"), ".homecloud")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")
TUNNEL_PID_FILE = os.path.join(SETTINGS_DIR, "tunnel.pid")
DAEMON_PID_FILE = os.path.join(SETTINGS_DIR, "daemon.pid")
DAEMON_LOG = os.path.join(SETTINGS_DIR, "daemon.log")
AUTOSTART_MARK_BEGIN = "# >>> homecloud autostart >>>"
AUTOSTART_MARK_END = "# <<< homecloud autostart <<<"

IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "ico", "avif", "heic", "jfif"}
VIDEO_EXT = {"mp4", "mkv", "avi", "mov", "webm", "m4v", "ts", "flv", "wmv", "mpg", "mpeg", "3gp"}
AUDIO_EXT = {"mp3", "flac", "wav", "m4a", "aac", "ogg", "opus", "wma", "ape", "mid"}
DOC_EXT = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "md", "csv", "rtf",
           "epub", "mobi", "log", "ini", "cfg", "conf"}
ARCHIVE_EXT = {"zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso", "mrpack", "jar", "apk", "exe", "msi"}
CODE_EXT = {"js", "ts", "jsx", "tsx", "py", "java", "c", "cpp", "h", "cs", "go", "rs", "sh", "bat",
            "ps1", "json", "xml", "html", "css", "yml", "yaml", "toml", "sql", "php", "rb", "kt"}

MIME_OVERRIDE = {
    ".md": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".json": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".csv": "text/plain; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
}


# ---------------- 设置 / 自启 / 内网穿透 ----------------
def default_settings():
    return {"autostart": False, "tunnel": {"enabled": False}, "root": "", "port": 8899,
            "appearance": {"color": "#2563eb", "icon": "cloud", "theme": "default", "density": "normal"}}


def load_settings():
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    base = default_settings()
    base.update(data)
    if not isinstance(base.get("tunnel"), dict):
        base["tunnel"] = {"enabled": False}
    return base


def save_settings(data):
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SETTINGS_FILE)


SECURITY_LOG_FILE = os.path.join(SETTINGS_DIR, "security.log")
_share_hits = {}
_share_hits_lock = threading.Lock()
SHARE_HIT_WINDOW = 60
_guest_lock = threading.Lock()


def share_hit_recent(token, ip):
    key = (token, ip)
    with _share_hits_lock:
        return time.time() - _share_hits.get(key, 0) < SHARE_HIT_WINDOW


def share_hit_mark(token, ip):
    key = (token, ip)
    with _share_hits_lock:
        _share_hits[key] = time.time()
        if len(_share_hits) > 500:
            cutoff = time.time() - 3600
            for k in [k for k, v in _share_hits.items() if v < cutoff]:
                _share_hits.pop(k, None)
_sec_lock = threading.Lock()
_sec_recent = []
_login_fail = {}
_login_lock = threading.Lock()
LOGIN_WINDOW = 600
LOGIN_MAX = 5
LOGIN_BLOCK = 60


def security_log(kind, ip="", path="", ua="", detail=""):
    rec = {"at": int(time.time()), "kind": str(kind)[:24], "ip": str(ip or "")[:45],
           "path": str(path or "")[:200], "ua": str(ua or "")[:120],
           "detail": str(detail or "")[:200]}
    try:
        with _sec_lock:
            _sec_recent.append(rec)
            if len(_sec_recent) > 300:
                del _sec_recent[:len(_sec_recent) - 300]
        with open(SECURITY_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if os.path.getsize(SECURITY_LOG_FILE) > 1024 * 1024:
            try:
                os.replace(SECURITY_LOG_FILE, SECURITY_LOG_FILE + ".1")
            except OSError:
                pass
    except OSError:
        pass


def login_block_left(ip):
    with _login_lock:
        rec = _login_fail.get(ip)
        if not rec:
            return 0
        return max(0, int(rec.get("until", 0) - time.time()))


def login_record_fail(ip):
    with _login_lock:
        now = time.time()
        rec = _login_fail.setdefault(ip, {"times": [], "until": 0})
        rec["times"] = [t for t in rec["times"] if now - t < LOGIN_WINDOW]
        rec["times"].append(now)
        if len(rec["times"]) >= LOGIN_MAX:
            extra = min(3, len(rec["times"]) - LOGIN_MAX)
            rec["until"] = now + min(900, LOGIN_BLOCK * (2 ** extra))


def login_clear(ip):
    with _login_lock:
        _login_fail.pop(ip, None)


AVATAR_DIR = os.path.join(SETTINGS_DIR, "avatars")
AVATAR_TYPES = {"image/png": ".png", "image/jpeg": ".jpg",
                "image/webp": ".webp", "image/gif": ".gif"}
APPEARANCE_ICONS = {
    "cloud": "M7 19a5.5 5.5 0 0 1-.6-10.96A6.5 6.5 0 0 1 19 10.7 4.15 4.15 0 0 1 18.6 19H7Z",
    "folder": "M3 6.5A2.5 2.5 0 0 1 5.5 4h3.9c.7 0 1.36.3 1.82.83l.9 1.04c.23.27.57.43.92.43H19a2 2 0 0 1 2 2V17a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17V6.5Z",
    "star": "M12 2.5l2.9 5.9 6.5.9-4.7 4.6 1.1 6.5L12 17.3l-5.8 3.1 1.1-6.5L2.6 9.3l6.5-.9L12 2.5Z",
    "heart": "M12 21s-8-4.6-8-10a4.7 4.7 0 0 1 8-3.3A4.7 4.7 0 0 1 20 11c0 5.4-8 10-8 10Z",
    "bolt": "M13 2 4 14h6l-1 8 9-12h-6l1-8Z",
    "moon": "M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11Z",
}


def avatar_key(account):
    return hashlib.sha1(("avatar|" + (account or "admin")).encode("utf-8")).hexdigest()


def avatar_file(account):
    if not os.path.isdir(AVATAR_DIR):
        return ""
    key = avatar_key(account)
    for ext in (".png", ".jpg", ".webp", ".gif"):
        path = os.path.join(AVATAR_DIR, key + ext)
        if os.path.exists(path):
            return path
    return ""


def avatar_url(account):
    return "/avatar/" + urllib.parse.quote(account or "admin")


def get_appearance():
    settings = load_settings()
    app = settings.get("appearance") or {}
    if not isinstance(app, dict):
        app = {}
    color = str(app.get("color") or "#2563eb")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        color = "#2563eb"
    icon = str(app.get("icon") or "cloud")
    if icon not in APPEARANCE_ICONS:
        icon = "cloud"
    theme = str(app.get("theme") or "default")
    if theme not in APPEARANCE_THEMES:
        theme = "default"
    density = str(app.get("density") or "normal")
    if density not in APPEARANCE_DENSITIES:
        density = "normal"
    return {"color": color.lower(), "icon": icon, "theme": theme, "density": density}


def app_icon_svg(color, icon):
    path = APPEARANCE_ICONS.get(icon) or APPEARANCE_ICONS["cloud"]
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            '<rect width="24" height="24" rx="5" fill="%s"/>'
            '<path d="%s" fill="#fff"/></svg>' % (color, path))


def hook_installed():
    for path in (os.path.expanduser("~/.profile"), os.path.expanduser("~/.bashrc")):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                if AUTOSTART_MARK_BEGIN in f.read():
                    return True
        except OSError:
            continue
    return False


def _autostart_block(app_dir):
    hook = os.path.join(app_dir, "scripts", "boot-hook.sh")
    return ('%s\n[ -x "%s" ] && ( "%s" >/dev/null 2>&1 & ) 2>/dev/null\n%s\n'
            % (AUTOSTART_MARK_BEGIN, hook, hook, AUTOSTART_MARK_END))


def install_hook(app_dir, enabled):
    block = _autostart_block(app_dir)
    for path in (os.path.expanduser("~/.profile"), os.path.expanduser("~/.bashrc")):
        try:
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    text = f.read()
            except FileNotFoundError:
                text = ""
            text = re.sub(
                r"\n?%s.*?%s\n?" % (re.escape(AUTOSTART_MARK_BEGIN), re.escape(AUTOSTART_MARK_END)),
                "\n", text, flags=re.S)
            if enabled:
                text = text.rstrip("\n") + "\n\n" + block
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            except OSError:
                pass
        except Exception:
            pass
    return hook_installed()


def daemon_pid():
    try:
        pid = int(open(DAEMON_PID_FILE, "r", encoding="utf-8").read().strip())
        os.kill(pid, 0)
        return pid
    except Exception:
        return None


def start_daemon(app_dir):
    if daemon_pid():
        return True
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    log = open(DAEMON_LOG, "ab")
    try:
        subprocess.Popen(
            [sys.executable, os.path.join(app_dir, "scripts", "daemon.py")],
            cwd=app_dir, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True, close_fds=True)
    except Exception:
        pass
    finally:
        try:
            log.close()
        except Exception:
            pass
    time.sleep(0.8)
    return bool(daemon_pid())


def stop_daemon():
    pid = daemon_pid()
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        time.sleep(0.4)
    try:
        os.remove(DAEMON_PID_FILE)
    except OSError:
        pass


def mask_ip(ip):
    """把真实局域网 IP 打成 192.168.×.××× 这种码，避免终端截图/日志泄露。"""
    if not ip:
        return ip
    if ":" in ip:
        parts = [p for p in ip.split(":") if p]
        return ":".join(parts[:2]) + ":…"
    parts = ip.split(".")
    if len(parts) == 4:
        return "%s.%s.×.×××" % (parts[0], parts[1])
    return "×.×.×.×"


def list_addresses():
    out = []
    try:
        for _idx, name in socket.if_nameindex():
            ip = None
            try:
                if platform.system() != "Windows":
                    import fcntl
                    import struct
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    r = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name.encode()[:15]))
                    ip = socket.inet_ntoa(r[20:24])
                    s.close()
            except Exception:
                ip = None
            if ip and not ip.startswith("127."):
                out.append({"iface": name, "ip": ip})
    except Exception:
        pass
    if not out:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("223.5.5.5", 80))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127."):
                out.append({"iface": "default", "ip": ip})
        except Exception:
            pass
    for a in out:
        a["ip_display"] = mask_ip(a["ip"])
        name = a["iface"].lower()
        if name.startswith(("wlan", "wl", "eth", "en", "wlp", "enp", "ens")):
            a["kind"] = "lan"
        elif name.startswith(("ccmni", "rmnet", "wwan", "rmnet_data")):
            a["kind"] = "mobile"
        else:
            a["kind"] = "other"
    return out


def cloudflared_asset():
    system = platform.system().lower()
    machine = platform.machine().lower()
    if "arm" in machine or "aarch" in machine:
        arch = "arm64" if machine in ("aarch64", "arm64") else "arm"
    elif machine in ("x86_64", "amd64"):
        arch = "amd64"
    else:
        arch = "amd64"
    if system == "windows":
        return "cloudflared-windows-%s.exe" % arch
    return "cloudflared-linux-%s" % arch


class TunnelManager:
    """用 Cloudflare 免费快速隧道把 127.0.0.1:port 映射到公网（无需账号）。"""

    def __init__(self, port):
        self.port = port
        self.state = "idle"      # idle / starting / running / error
        self.stage = ""
        self.url = ""
        self.error = ""
        self.started_at = 0
        self.proc = None
        self.lock = threading.Lock()
        self.manual_stop = False
        self.retry_count = 0
        self._cleanup_orphan()

    def bin_path(self):
        env = os.environ.get("HC_CLOUDFLARED_BIN")
        if env:
            return env
        name = "cloudflared.exe" if platform.system() == "Windows" else "cloudflared"
        return os.path.join(SETTINGS_DIR, "bin", name)

    def _cleanup_orphan(self):
        try:
            pid = int(open(TUNNEL_PID_FILE, "r", encoding="utf-8").read().strip())
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
        try:
            os.remove(TUNNEL_PID_FILE)
        except OSError:
            pass

    def status(self):
        proc = self.proc
        if proc is not None and self.state == "running" and proc.poll() is not None:
            self.state = "error"
            self.error = "隧道进程已经退出"
            self.url = ""
        bin_ok = os.path.exists(self.bin_path()) and os.path.getsize(self.bin_path()) > 8 * 1024 * 1024
        return {
            "state": self.state, "stage": self.stage, "url": self.url, "error": self.error,
            "since": self.started_at, "provider": "cloudflared", "installed": bin_ok,
            "auto_retry": bool(self.state == "error" and not self.manual_stop),
            "retry_count": self.retry_count,
        }

    def start(self):
        with self.lock:
            if self.state in ("starting", "running"):
                return
            self.manual_stop = False
        self.retry_count = 0
        self._begin(0)

    def _begin(self, attempt):
        with self.lock:
            if self.manual_stop:
                return
            self.state = "starting"
            self.stage = "准备中" if attempt == 0 else ("第 %d 次自动重试" % attempt)
            self.url = ""
            self.error = ""
            self.started_at = int(time.time())
        threading.Thread(target=self._run, args=(attempt,), daemon=True).start()

    def _retry_after(self, attempt, delay):
        for _ in range(max(1, delay)):
            if self.manual_stop:
                return
            time.sleep(1)
        if self.manual_stop:
            return
        if self.state == "error":
            self._begin(attempt)

    def _download(self):
        os.makedirs(os.path.dirname(self.bin_path()), exist_ok=True)
        self.stage = "首次使用，下载 cloudflared（约 36MB）"
        name = cloudflared_asset()
        urls = [
            "https://ghfast.top/https://github.com/cloudflare/cloudflared/releases/latest/download/" + name,
            "https://github.com/cloudflare/cloudflared/releases/latest/download/" + name,
        ]
        dest = self.bin_path()
        part = dest + ".part"
        last = None
        for url in urls:
            try:
                self._download_range(url, part)
                os.replace(part, dest)
                try:
                    os.chmod(dest, 0o755)
                except OSError:
                    pass
                if os.path.getsize(dest) < 8 * 1024 * 1024:
                    raise RuntimeError("下载的文件太小")
                return
            except Exception as e:
                last = e
                continue
        raise RuntimeError("下载 cloudflared 失败：%s" % last)

    def _download_range(self, url, part):
        """4MB 分块 + 断点续传 + 重试，网络抖动也能下完。"""
        chunk_size = 4 * 1024 * 1024
        total = None
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-0"})
            with urllib.request.urlopen(req, timeout=45) as r:
                match = re.search(r"/(\d+)", r.headers.get("Content-Range") or "")
                if match:
                    total = int(match.group(1))
                r.read(1)
        except Exception:
            total = None
        if not total:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            return
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if have >= total:
            return
        with open(part, "ab") as f:
            while have < total:
                end = min(have + chunk_size, total) - 1
                ok = False
                for attempt in range(8):
                    try:
                        req = urllib.request.Request(url, headers={
                            "User-Agent": "Mozilla/5.0",
                            "Range": "bytes=%d-%d" % (have, end),
                        })
                        with urllib.request.urlopen(req, timeout=45) as r:
                            data = r.read()
                        if len(data) != end - have + 1:
                            raise RuntimeError("分块长度不对")
                        f.write(data)
                        f.flush()
                        have += len(data)
                        self.stage = "下载 cloudflared %d%%" % int(have * 100 / total)
                        ok = True
                        break
                    except Exception:
                        time.sleep(1.5 + attempt)
                if not ok:
                    raise RuntimeError("分块下载失败（第 %d 字节）" % have)

    def _run(self, attempt=0):
        try:
            bin_path = self.bin_path()
            if (not os.path.exists(bin_path)) or os.path.getsize(bin_path) < 8 * 1024 * 1024:
                self._download()
            self.stage = "建立隧道连接"
            cmd = [self.bin_path(), "tunnel", "--no-autoupdate", "--protocol", "http2",
                   "--url", "http://127.0.0.1:%d" % self.port]
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True,
                universal_newlines=True, errors="ignore", bufsize=1)
            try:
                with open(TUNNEL_PID_FILE, "w", encoding="utf-8") as f:
                    f.write(str(self.proc.pid))
            except OSError:
                pass
            deadline = time.time() + 90
            while time.time() < deadline:
                line = self.proc.stdout.readline()
                if not line:
                    if self.proc.poll() is not None:
                        break
                    continue
                m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
                if m:
                    self.url = m.group(0)
                    self.state = "running"
                    self.stage = "已连接"
                    self.error = ""
                    self.retry_count = attempt
                    break
            if self.state != "running":
                raise RuntimeError("启动超时：90 秒内没有拿到公网地址")
            def drain():
                try:
                    for _ in self.proc.stdout:
                        pass
                except Exception:
                    pass
            threading.Thread(target=drain, daemon=True).start()
        except Exception as e:
            self.state = "error"
            self.stage = ""
            if self.manual_stop:
                self.error = str(e)[:400]
                return
            if attempt >= 10:
                self.error = (str(e) + "（自动重试 10 次仍未成功，请稍后手动重试）")[:400]
                return
            delay = min(300, 90 * (attempt + 1))
            self.error = (str(e) + "（%d 秒后自动重试）" % delay)[:400]
            threading.Thread(target=self._retry_after, args=(attempt + 1, delay), daemon=True).start()

    def stop(self):
        self.manual_stop = True
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        self.proc = None
        try:
            os.remove(TUNNEL_PID_FILE)
        except OSError:
            pass
        with self.lock:
            self.state = "idle"
            self.stage = ""
            self.url = ""
            self.error = ""


def system_status(httpd):
    settings = load_settings()
    return {
        "version": VERSION,
        "name": httpd.cloud.name,
        "uptime": int(time.time() - httpd.started_at),
        "root": httpd.cloud.root,
        "port": httpd.server_address[1],
        "addresses": list_addresses(),
        "autostart": {
            "enabled": bool(settings.get("autostart")),
            "hook_installed": hook_installed(),
            "daemon_running": daemon_pid() is not None,
            "platform": platform.system(),
        },
        "tunnel": httpd.tunnel.status(),
        "trash_days": int(settings.get("trash_days") or 0),
        "auth": {"enabled": bool(httpd.cloud.auth and httpd.cloud.auth.enabled()),
                 "multi_user": bool(httpd.cloud.auth and httpd.cloud.auth.multi_user())},
        "settings_dir": SETTINGS_DIR,
    }


def set_autostart(httpd, enabled):
    settings = load_settings()
    settings["autostart"] = bool(enabled)
    save_settings(settings)
    if enabled:
        install_hook(APP_DIR, True)
        start_daemon(APP_DIR)
    else:
        install_hook(APP_DIR, False)
        stop_daemon()
    return hook_installed()


class AuthManager:
    """访问密码 + 多用户：PBKDF2 存哈希，登录会话持久化在 settings.json。"""

    ADMIN = "_owner"

    def __init__(self, settings):
        self.settings = settings
        auth = settings.setdefault("auth", {})
        if not isinstance(auth, dict):
            auth = {}
            settings["auth"] = auth
        raw = auth.get("sessions")
        self.sessions = {}
        if isinstance(raw, list):
            for token in raw:
                self.sessions[token] = self.ADMIN
        elif isinstance(raw, dict):
            self.sessions = {str(k): str(v) for k, v in raw.items()}
        users = settings.setdefault("users", {})
        if not isinstance(users, dict):
            settings["users"] = users = {}
        self.users = users
        self._lock = threading.Lock()
        if not auth.get("local_token"):
            auth["local_token"] = secrets.token_hex(24)
            self._save()

    def _save(self):
        auth = self.settings.setdefault("auth", {})
        auth["sessions"] = dict(list(self.sessions.items())[-80:])
        save_settings(self.settings)

    def enabled(self):
        return self.enabled_owner() or bool(self.users)

    def enabled_owner(self):
        return bool(self.settings.get("auth", {}).get("hash"))

    def multi_user(self):
        return bool(self.users)

    def local_token(self):
        return str(self.settings.get("auth", {}).get("local_token") or "")

    def set_password(self, password):
        auth = self.settings.setdefault("auth", {})
        if password:
            salt = secrets.token_hex(16)
            auth["salt"] = salt
            auth["hash"] = _hash_password(password, salt)
        else:
            auth.pop("hash", None)
            auth.pop("salt", None)
        with self._lock:
            self.sessions = {k: v for k, v in self.sessions.items() if v != self.ADMIN}
        self._save()

    def verify_owner(self, password):
        auth = self.settings.get("auth", {})
        if not auth.get("hash"):
            return True
        try:
            return hmac.compare_digest(_hash_password(password or "", auth.get("salt") or ""),
                                       auth["hash"])
        except Exception:
            return False

    def add_user(self, name, password, root, readonly=False):
        name = (name or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fa5]{1,24}", name):
            raise ValueError("用户名只能用 1-24 位中英文/数字/_/-")
        if name in self.users or name in ("admin", "管理员", self.ADMIN):
            raise ValueError("用户名已存在")
        if len(password or "") < 4:
            raise ValueError("密码至少 4 位")
        root = (root or "").strip().strip("/")
        if any(part in ("..", ".") for part in root.split("/") if part):
            raise ValueError("目录名不合法")
        salt = secrets.token_hex(16)
        self.users[name] = {
            "name": name, "salt": salt, "hash": _hash_password(password, salt),
            "root": root or name, "readonly": bool(readonly),
            "created_at": int(time.time()),
        }
        self._save()
        return self.users[name]

    def update_user(self, name, new_name=None, password=None, readonly=None):
        user = self.users.get(name)
        if not user:
            raise ValueError("用户不存在")
        final = (new_name or name).strip()
        if final != name:
            if not re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fa5]{1,24}", final):
                raise ValueError("用户名只能用 1-24 位中英文/数字/_/-")
            if final in self.users or final in ("admin", "管理员", self.ADMIN):
                raise ValueError("用户名已存在")
            self.users.pop(name)
            user["name"] = final
            self.users[final] = user
            with self._lock:
                self.sessions = {k: (final if v == name else v)
                                 for k, v in self.sessions.items()}
        if password:
            if len(password) < 4:
                raise ValueError("密码至少 4 位")
            salt = secrets.token_hex(16)
            user["salt"] = salt
            user["hash"] = _hash_password(password, salt)
        if readonly is not None:
            user["readonly"] = bool(readonly)
        self._save()
        return final

    def delete_user(self, name):
        if name not in self.users:
            raise ValueError("用户不存在")
        self.users.pop(name, None)
        with self._lock:
            self.sessions = {k: v for k, v in self.sessions.items() if v != name}
        self._save()

    def verify_user(self, name, password):
        user = self.users.get(name)
        if not user:
            return False
        try:
            return hmac.compare_digest(_hash_password(password or "", user.get("salt") or ""),
                                       user.get("hash", ""))
        except Exception:
            return False

    def login(self, username, password):
        if not self.enabled():
            return None
        username = (username or "").strip()
        if username in ("", "admin", "管理员", self.ADMIN):
            return self._issue(self.ADMIN) if self.verify_owner(password) else None
        return self._issue(username) if self.verify_user(username, password) else None

    def _issue(self, account):
        token = secrets.token_hex(24)
        with self._lock:
            self.sessions[token] = account
        self._save()
        return token

    def issue_admin_session(self):
        return self._issue(self.ADMIN)

    def account_for(self, token):
        if not self.enabled():
            return self.ADMIN
        with self._lock:
            return self.sessions.get(token or "")

    def valid(self, token):
        if not self.enabled():
            return True
        with self._lock:
            return bool(token and token in self.sessions)

    def revoke(self, token):
        with self._lock:
            self.sessions.pop(token, None)
        self._save()

    def scope_root(self, account):
        if account in (None, self.ADMIN):
            return ""
        user = self.users.get(account) or {}
        return user.get("root") or account

    def readonly(self, account):
        if account in (None, self.ADMIN):
            return False
        return bool((self.users.get(account) or {}).get("readonly"))

    def is_admin(self, account):
        return account in (None, self.ADMIN)

    def list_users(self):
        out = []
        for name, user in self.users.items():
            out.append({"name": name, "root": user.get("root") or name,
                        "readonly": bool(user.get("readonly")),
                        "created_at": user.get("created_at", 0)})
        out.sort(key=lambda item: item["created_at"])
        return out


def _hash_password(password, salt_hex):
    try:
        salt = bytes.fromhex(salt_hex or "")
    except ValueError:
        salt = b""
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120000).hex()


def photo_backup_defaults():
    return {"enabled": False, "src": "/sdcard/DCIM/Camera", "dest": "手机相册",
            "interval_minutes": 60, "last_run": 0, "last_result": "", "running": False,
            "history": [], "exclude": "", "types": ["image", "video"],
            "delete_after": False}


def photo_backup_settings():
    settings = load_settings()
    photo = settings.get("photo") or {}
    merged = photo_backup_defaults()
    if isinstance(photo, dict):
        merged.update(photo)
    return settings, merged


def photo_backup_status():
    _settings, photo = photo_backup_settings()
    out = {key: photo.get(key) for key in ("enabled", "src", "dest",
                                           "interval_minutes", "last_run",
                                           "last_result", "running")}
    history = photo.get("history")
    out["history"] = history if isinstance(history, list) else []
    out["exclude"] = str(photo.get("exclude") or "")
    types = photo.get("types")
    if not isinstance(types, list) or not types:
        types = ["image", "video"]
    out["types"] = [t for t in types if t in ("image", "video", "file")]
    out["delete_after"] = bool(photo.get("delete_after"))
    return out


_photo_lock = threading.Lock()


def photo_backup_run(cloud):
    with _photo_lock:
        settings, photo = photo_backup_settings()
        if photo.get("running"):
            return photo
        photo["running"] = True
        settings["photo"] = photo
        save_settings(settings)
        try:
            src = photo.get("src") or ""
            dest = os.path.join(cloud._root, photo.get("dest") or "手机相册")
            script = os.path.join(APP_DIR, "tools", "backup_photos.py")
            if not src or not os.path.isdir(src):
                result = "来源目录不存在：%s" % src
            else:
                cmd = [sys.executable, script, "--src", src, "--dest", dest]
                types = photo.get("types")
                if isinstance(types, list) and types:
                    cmd += ["--types", ",".join(str(t) for t in types)]
                if photo.get("delete_after"):
                    cmd += ["--delete-after"]
                exclude = str(photo.get("exclude") or "").strip()
                if exclude:
                    cmd += ["--exclude", exclude]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
                lines = (proc.stdout or "").strip().splitlines()
                result = lines[-1] if lines else ("备份脚本退出码 %d" % proc.returncode)
        except Exception as e:
            result = ("备份失败：%r" % (e,))[:300]
        settings, photo = photo_backup_settings()
        photo["running"] = False
        photo["last_run"] = int(time.time())
        photo["last_result"] = str(result)[:300]
        history = photo.get("history")
        if not isinstance(history, list):
            history = []
        history.append({"at": photo["last_run"], "result": str(result)[:300]})
        photo["history"] = history[-30:]
        settings["photo"] = photo
        save_settings(settings)
        return photo


def photo_backup_loop(cloud):
    while True:
        try:
            _settings, photo = photo_backup_settings()
            interval = max(5, int(photo.get("interval_minutes") or 60)) * 60
            if photo.get("enabled") and int(time.time()) - int(photo.get("last_run") or 0) >= interval:
                photo_backup_run(cloud)
        except Exception:
            pass
        time.sleep(30)


def photo_backup_update(data, cloud):
    action = str(data.get("action") or "save")
    settings, photo = photo_backup_settings()
    if action in ("save", "enable", "disable"):
        if "src" in data:
            photo["src"] = str(data.get("src") or "").strip()
        if "dest" in data:
            photo["dest"] = str(data.get("dest") or "").strip().strip("/") or "手机相册"
        if "exclude" in data:
            photo["exclude"] = str(data.get("exclude") or "").strip()[:300]
        if "types" in data:
            raw = data.get("types")
            if isinstance(raw, str):
                raw = raw.split(",")
            picked = []
            if isinstance(raw, list):
                for item in raw:
                    item = str(item).strip().lower()
                    if item in ("image", "video", "file") and item not in picked:
                        picked.append(item)
            if not picked:
                raise ValueError("至少勾选一种备份类型（图片 / 视频 / 文件）")
            photo["types"] = picked
        if "delete_after" in data:
            photo["delete_after"] = bool(data.get("delete_after"))
        if "interval_minutes" in data:
            try:
                photo["interval_minutes"] = max(5, int(data.get("interval_minutes")))
            except (TypeError, ValueError):
                pass
        if action == "enable":
            photo["enabled"] = True
        if action == "disable":
            photo["enabled"] = False
        if action == "save":
            photo["last_result"] = ""
        settings["photo"] = photo
        save_settings(settings)
        return photo_backup_status()
    if action == "run":
        settings["photo"] = photo
        save_settings(settings)
        threading.Thread(target=photo_backup_run, args=(cloud,), daemon=True).start()
        return photo_backup_status()
    raise ValueError("action 不合法")


# ---------------- 手机备份（v2.0） ----------------
def backup_default_device():
    for key in ("HC_DEVICE_NAME", "DEVICE_NAME"):
        value = os.environ.get(key)
        if value:
            return str(value)[:40]
    try:
        host = open("/proc/sys/kernel/hostname", "r", encoding="utf-8").read().strip()
        if host and host.lower() not in ("localhost", "android", "buildhost", "localhost.localdomain"):
            return host[:40]
    except Exception:
        pass
    return "我的手机"


def backup_defaults():
    return {
        "enabled": False,
        "device": backup_default_device(),
        "interval_minutes": 720,
        "keep_snapshots": 0,
        "exclude": "Screenshots,.thumbnails,.trashed,.nomedia",
        "last_run": 0, "last_result": "", "running": False, "history": [],
        "sources": [
            {"id": "photos", "label": "照片 / 视频", "paths": "/sdcard/DCIM",
             "types": ["image", "video"], "max_depth": 0, "enabled": True},
            {"id": "docs", "label": "文档 / 录音 / 压缩包", "paths": "/sdcard/Documents;/sdcard/Music",
             "types": ["file"], "max_depth": 4, "enabled": True},
            {"id": "apk", "label": "安装包（APK）", "paths": "/sdcard/Download;/sdcard/Documents",
             "types": ["apk"], "max_depth": 2, "enabled": True},
        ],
        "data_sources": [
            {"id": "data", "label": "联系人 / 短信导出文件",
             "paths": "/sdcard/Download;/sdcard/Documents;/sdcard/我的文件",
             "types": ["data"], "max_depth": 2, "enabled": True},
        ],
    }


def _sanitize_backup_sources(raw, fallback):
    out = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or "").strip()[:40]
            if not sid:
                continue
            types_raw = item.get("types") or []
            if isinstance(types_raw, str):
                types_raw = types_raw.split(",")
            types = []
            if isinstance(types_raw, list):
                for t in types_raw:
                    t = str(t).strip().lower()
                    if t in ("image", "video", "file", "apk", "data") and t not in types:
                        types.append(t)
            if not types:
                types = ["image", "video"]
            try:
                depth = max(0, int(item.get("max_depth") or 0))
            except (TypeError, ValueError):
                depth = 0
            out.append({
                "id": sid,
                "label": str(item.get("label") or sid)[:60],
                "paths": str(item.get("paths") or "").strip()[:600],
                "types": types,
                "max_depth": depth,
                "enabled": bool(item.get("enabled", True)),
            })
    return out if out else fallback


def backup_settings():
    settings = load_settings()
    cfg = settings.get("backup")
    defaults = backup_defaults()
    if not isinstance(cfg, dict):
        # 旧版「相册自动备份」配置自动迁移成新备份来源
        photo = settings.get("photo") or {}
        cfg = dict(defaults)
        if isinstance(photo, dict) and photo:
            try:
                cfg["enabled"] = bool(photo.get("enabled"))
                cfg["interval_minutes"] = max(5, int(photo.get("interval_minutes") or 720))
                photo_src = str(photo.get("src") or "").strip()
                if photo_src:
                    types = [t for t in (photo.get("types") or ["image", "video"])
                             if t in ("image", "video", "file")] or ["image", "video"]
                    cfg["sources"] = ([{"id": "photos", "label": "照片 / 视频", "paths": photo_src,
                                        "types": types, "max_depth": 0, "enabled": True}]
                                      + [s for s in defaults["sources"] if s.get("id") != "photos"])
                exclude = str(photo.get("exclude") or "").strip()
                if exclude:
                    cfg["exclude"] = exclude
            except Exception:
                pass
        settings["backup"] = cfg
        save_settings(settings)
    else:
        merged = dict(defaults)
        merged.update(cfg)
        merged["sources"] = _sanitize_backup_sources(cfg.get("sources"), defaults["sources"])
        merged["data_sources"] = _sanitize_backup_sources(cfg.get("data_sources"), defaults["data_sources"])
        cfg = merged
    return settings, cfg


def backup_status():
    settings, cfg = backup_settings()
    snapshots = []
    if backup_engine is not None:
        try:
            root = settings.get("root") or ""
            if root and os.path.isdir(root):
                snapshots = backup_engine.list_snapshots(root, cfg.get("device") or "我的手机")
        except Exception:
            snapshots = []
    total = sum(int(s.get("stored_bytes") or 0) for s in snapshots)
    return {
        "enabled": bool(cfg.get("enabled")),
        "device": cfg.get("device") or "我的手机",
        "interval_minutes": int(cfg.get("interval_minutes") or 720),
        "keep_snapshots": int(cfg.get("keep_snapshots") or 0),
        "exclude": cfg.get("exclude") or "",
        "sources": cfg.get("sources"),
        "data_sources": cfg.get("data_sources"),
        "last_run": int(cfg.get("last_run") or 0),
        "last_result": cfg.get("last_result") or "",
        "running": bool(cfg.get("running")),
        "history": cfg.get("history") if isinstance(cfg.get("history"), list) else [],
        "snapshots": snapshots,
        "total_bytes": total,
        "backup_dir": "备份/" + str(cfg.get("device") or "我的手机"),
    }


_backup_state = {"running": False}
_backup_lock = threading.Lock()


def backup_run_async(cloud):
    if _backup_state["running"]:
        return {"started": False, "error": "备份正在进行中"}
    threading.Thread(target=_backup_run_worker, args=(cloud,), daemon=True).start()
    return {"started": True}


def _backup_run_worker(cloud):
    with _backup_lock:
        _backup_state["running"] = True
        settings, cfg = backup_settings()
        cfg["running"] = True
        settings["backup"] = cfg
        save_settings(settings)
        try:
            if backup_engine is None:
                raise RuntimeError("备份引擎缺失（tools/backup.py）")
            result = backup_engine.run_backup(
                cloud._root, cfg.get("device") or "我的手机",
                cfg.get("sources") or [], cfg.get("data_sources") or [],
                cfg.get("exclude") or "", int(cfg.get("keep_snapshots") or 0))
            text = "完成：%d 个文件（新增 %d，秒传 %d），新增 %.1f MB，数据文件 %d 个" % (
                result.get("files", 0), result.get("copied", 0), result.get("linked", 0),
                (result.get("bytes") or 0) / 1048576.0, result.get("data", 0))
        except Exception as e:
            result = {"ok": False, "error": str(e)[:300]}
            text = "失败：" + str(e)[:240]
        settings, cfg = backup_settings()
        cfg["running"] = False
        cfg["last_run"] = int(time.time())
        cfg["last_result"] = text[:300]
        history = cfg.get("history") if isinstance(cfg.get("history"), list) else []
        history.append({"at": cfg["last_run"], "result": text[:300],
                        "snapshot": (result or {}).get("snapshot") or ""})
        cfg["history"] = history[-30:]
        settings["backup"] = cfg
        save_settings(settings)
        _backup_state["running"] = False
        return result


def backup_loop(cloud):
    while True:
        try:
            _settings, cfg = backup_settings()
            interval = max(5, int(cfg.get("interval_minutes") or 720)) * 60
            if (cfg.get("enabled") and not cfg.get("running")
                    and int(time.time()) - int(cfg.get("last_run") or 0) >= interval):
                backup_run_async(cloud)
        except Exception:
            pass
        time.sleep(30)


def trash_auto_loop(cloud):
    while True:
        try:
            days = int(load_settings().get("trash_days") or 0)
            if days > 0:
                cloud.purge_old_trash(days)
        except Exception:
            pass
        time.sleep(1800)


def backup_update(data, cloud):
    action = str(data.get("action") or "save")
    settings, cfg = backup_settings()
    if action in ("save", "enable", "disable"):
        if "device" in data:
            cfg["device"] = str(data.get("device") or "我的手机").strip()[:40] or "我的手机"
        if "sources" in data:
            cfg["sources"] = _sanitize_backup_sources(data.get("sources"), cfg.get("sources") or [])
        if "data_sources" in data:
            cfg["data_sources"] = _sanitize_backup_sources(data.get("data_sources"), cfg.get("data_sources") or [])
        if "interval_minutes" in data:
            try:
                cfg["interval_minutes"] = max(5, int(data.get("interval_minutes")))
            except (TypeError, ValueError):
                pass
        if "keep_snapshots" in data:
            try:
                cfg["keep_snapshots"] = max(0, int(data.get("keep_snapshots")))
            except (TypeError, ValueError):
                pass
        if "exclude" in data:
            cfg["exclude"] = str(data.get("exclude") or "").strip()[:300]
        if action == "enable":
            cfg["enabled"] = True
        elif action == "disable":
            cfg["enabled"] = False
        settings["backup"] = cfg
        save_settings(settings)
        return backup_status()
    if action == "run":
        settings["backup"] = cfg
        save_settings(settings)
        started = backup_run_async(cloud)
        out = backup_status()
        out["started"] = bool(started.get("started"))
        out["error"] = started.get("error") or ""
        return out
    if action == "delete":
        sid = str(data.get("snapshot") or "").strip()
        if not sid:
            raise ValueError("缺少快照 id")
        if backup_engine is not None:
            backup_engine.delete_snapshot(cloud._root, cfg.get("device") or "我的手机", sid)
        return backup_status()
    raise ValueError("action 不合法")


def now_str():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def classify(name, is_dir):
    if is_dir:
        return "folder"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in DOC_EXT:
        return "doc"
    if ext in ARCHIVE_EXT:
        return "archive"
    if ext in CODE_EXT:
        return "code"
    return "file"


def ext_of(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


_NAME_TIME_RE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
    r"[-_. T]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d)(?:\d{1,3})?(?!\d)"
)
_EXIF_DT_RE = re.compile(r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})")
_shot_cache = {}
_shot_cache_lock = threading.Lock()


def _stamp_from_parts(y, mo, d, h, mi, sec):
    try:
        dt = datetime.datetime(int(y), int(mo), int(d), int(h), int(mi), int(sec))
        return int(time.mktime(dt.timetuple()))
    except (ValueError, OverflowError, OSError):
        return None


def _exif_datetime_stamp(text):
    if not text:
        return None
    m = _EXIF_DT_RE.match(str(text).strip())
    return _stamp_from_parts(*m.groups()) if m else None


def _parse_exif_tiff(tiff):
    if tiff[:6] == b"Exif\x00\x00":
        tiff = tiff[6:]
    if len(tiff) < 8:
        return None
    if tiff[:2] == b"II":
        bo = "<"
    elif tiff[:2] == b"MM":
        bo = ">"
    else:
        return None
    try:
        magic, off0 = struct.unpack(bo + "HI", tiff[2:8])
        if magic != 42:
            return None

        def read_ifd(off, wanted):
            out = {}
            if off <= 0 or off + 2 > len(tiff):
                return out
            count = struct.unpack(bo + "H", tiff[off:off + 2])[0]
            for i in range(min(count, 512)):
                e = off + 2 + i * 12
                if e + 12 > len(tiff):
                    break
                tag, typ, cnt = struct.unpack(bo + "HHI", tiff[e:e + 8])
                if tag not in wanted:
                    continue
                unit = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}.get(typ, 1)
                size = unit * cnt
                if size <= 4:
                    data = tiff[e + 8:e + 8 + size]
                else:
                    o = struct.unpack(bo + "I", tiff[e + 8:e + 12])[0]
                    if o < 0 or o + size > len(tiff):
                        continue
                    data = tiff[o:o + size]
                if typ == 2:
                    out[tag] = data.split(b"\x00")[0].decode("ascii", "ignore")
                elif typ == 4 and len(data) >= 4:
                    out[tag] = struct.unpack(bo + "I", data[:4])[0]
            return out

        d0 = read_ifd(off0, {0x0132, 0x8769})
        de = read_ifd(d0.get(0x8769, 0), {0x9003, 0x9004}) if d0.get(0x8769) else {}
        for val in (de.get(0x9003), de.get(0x9004), d0.get(0x0132)):
            stamp = _exif_datetime_stamp(val)
            if stamp:
                return stamp
    except Exception:
        return None
    return None


def _exif_from_jpeg(data):
    if data[:2] != b"\xff\xd8":
        return None
    pos = 2
    n = len(data)
    while pos + 4 <= n:
        if data[pos] != 0xff:
            pos += 1
            continue
        while pos < n and data[pos] == 0xff:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker in (0xd8, 0xd9) or 0xd0 <= marker <= 0xd7:
            continue
        if pos + 2 > n:
            break
        seglen = struct.unpack(">H", data[pos:pos + 2])[0]
        if seglen < 2:
            break
        seg = data[pos + 2:pos + seglen]
        if marker == 0xe1 and seg[:6] == b"Exif\x00\x00":
            return seg
        if marker == 0xda:
            break
        pos += seglen
    return None


def _exif_from_png(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        if typ == b"eXIf":
            return data[pos + 8:pos + 8 + length]
        if typ in (b"IDAT", b"IEND"):
            break
        pos += 12 + length
    return None


def _exif_from_webp(data):
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    pos = 12
    while pos + 8 <= len(data):
        typ = data[pos:pos + 4]
        length = struct.unpack("<I", data[pos + 4:pos + 8])[0]
        if typ == b"EXIF":
            return data[pos + 8:pos + 8 + length]
        pos += 8 + length + (length & 1)
    return None


def _name_timestamp(name):
    m = _NAME_TIME_RE.search(name or "")
    if not m:
        return None
    return _stamp_from_parts(*m.groups())


def image_shot_time(abs_path, name, ext, st):
    try:
        key = (abs_path, getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)), st.st_size)
    except Exception:
        key = (abs_path, 0, 0)
    with _shot_cache_lock:
        cached = _shot_cache.get(key)
    if cached is not None:
        return cached
    stamp, source = None, ""
    if ext in ("jpg", "jpeg", "jfif", "png", "webp"):
        try:
            with open(abs_path, "rb") as f:
                head = f.read(262144)
            if ext in ("jpg", "jpeg", "jfif"):
                raw = _exif_from_jpeg(head)
            elif ext == "png":
                raw = _exif_from_png(head)
            else:
                raw = _exif_from_webp(head)
            if raw:
                stamp = _parse_exif_tiff(raw)
                if stamp:
                    source = "exif"
        except Exception:
            stamp = None
    if not stamp:
        stamp = _name_timestamp(name)
        if stamp:
            source = "name"
    val = (stamp, source)
    with _shot_cache_lock:
        if len(_shot_cache) > 8000:
            _shot_cache.clear()
        _shot_cache[key] = val
    return val


def entry_of(abs_path, name, is_dir):
    st = None
    try:
        st = os.stat(abs_path)
        size = 0 if is_dir else st.st_size
        mtime = int(st.st_mtime)
    except OSError:
        size, mtime = 0, 0
    kind = classify(name, is_dir)
    out = {
        "name": name,
        "is_dir": is_dir,
        "size": size,
        "mtime": mtime,
        "kind": kind,
        "ext": ext_of(name),
    }
    if kind == "image" and not is_dir and st is not None:
        try:
            shot_at, shot_source = image_shot_time(abs_path, name, out["ext"], st)
        except Exception:
            shot_at, shot_source = None, ""
        out["shot_at"] = shot_at
        out["shot_source"] = shot_source
    return out


def safe_name(name):
    name = (name or "").strip().replace("\\", "/").split("/")[-1]
    if not name or name in (".", "..") or "\x00" in name:
        raise ValueError("文件名不合法")
    return name


def human_size(n):
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        n = 0
    if n < 1024:
        return "%d B" % int(n)
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024:
            break
    return ("%.1f %s" % (n, unit)) if n >= 10 else ("%.2f %s" % (n, unit))


SHARE_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
  background:linear-gradient(160deg,#1c2331,#283a58 70%,#1a2740);min-height:100vh;display:flex;
  align-items:flex-start;justify-content:center;padding:7vh 16px;color:#1f2937}
.card{width:min(720px,100%);background:#fff;border-radius:18px;box-shadow:0 30px 70px rgba(0,0,0,.35);
  overflow:hidden;animation:pop .25s ease}
@keyframes pop{from{transform:translateY(10px);opacity:0}to{transform:none;opacity:1}}
.head{padding:24px;background:linear-gradient(135deg,#f5f9ff,#eef4ff);border-bottom:1px solid #e8eef7;
  display:flex;align-items:center;gap:14px}
.logo{width:46px;height:46px;border-radius:13px;background:linear-gradient(150deg,#4f8df9,#2563eb);
  display:grid;place-items:center;flex:none;color:#fff}
.logo svg{width:26px;height:26px}
.title{font-size:18px;font-weight:600;word-break:break-all}
.meta{font-size:12.5px;color:#7f8ea6;margin-top:4px}
.body{padding:8px 18px 20px}
.btn{display:inline-block;background:linear-gradient(135deg,#4285f4,#2563eb);color:#fff;
  padding:10px 18px;border-radius:9px;font-size:13.5px;text-decoration:none;font-weight:500}
.bar{padding:14px 8px 4px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
ul{list-style:none}
li{border-bottom:1px solid #f0f4fa}
li:last-child{border-bottom:none}
a.row{display:flex;align-items:center;gap:10px;padding:12px 8px;text-decoration:none;color:#26364c;border-radius:8px}
a.row:hover{background:#f5f9ff}
.fname{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13.5px}
.fsize{color:#93a2b8;font-size:12px;flex:none}
.fbtn{color:#2563eb;font-size:12.5px;flex:none}
.foot{padding:14px 24px 18px;font-size:11.5px;color:#9aa8bd;border-top:1px solid #f0f4fa;text-align:center}
.note{color:#93a2b8;font-size:12.5px;margin:6px 8px 12px}
"""

SHARE_LOGO = ("<svg viewBox='0 0 24 24' fill='currentColor'>"
              "<path d='M7 19a5.5 5.5 0 0 1-.6-10.96A6.5 6.5 0 0 1 19 10.7 4.15 4.15 0 0 1 18.6 19H7Z'/></svg>")


def share_page_html(share, files, token):
    name = html.escape(share.get("name") or "文件")
    total = sum(int(sz or 0) for _, _, sz in files)
    if share.get("is_dir"):
        meta = "%d 个文件 · 共 %s" % (len(files), human_size(total))
    else:
        meta = human_size(share.get("size") or 0)
    exp = ("永久有效" if not share.get("expires_at")
           else time.strftime("%Y-%m-%d %H:%M", time.localtime(share["expires_at"])))
    rows = []
    for rel, fn, sz in files:
        href = "/s/%s/download" % token
        if rel:
            href += "?rel=" + urllib.parse.quote(rel)
        rows.append(
            '<li><a class="row" href="%s"><span class="fname">%s</span>'
            '<span class="fsize">%s</span><span class="fbtn">下载</span></a></li>'
            % (href, html.escape(fn), human_size(sz)))
    if not rows:
        rows.append('<li style="padding:16px 8px;color:#9aa8bd">空文件夹</li>')
    zip_btn = ""
    if share.get("is_dir") and len(files) > 1:
        zip_btn = '<a class="btn" href="/s/%s/download?zip=1">打包下载全部</a>' % token
    stats_bits = []
    views = int(share.get("views") or 0)
    if views:
        stats_bits.append("已被访问 %d 次" % views)
    downloads = int(share.get("downloads") or 0)
    if downloads:
        stats_bits.append("已下载 %d 次" % downloads)
    stats_line = (" · " + " · ".join(stats_bits)) if stats_bits else ""
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>%s · 我的云盘</title><style>%s</style></head><body>"
        "<div class='card'><div class='head'><div class='logo'>%s</div>"
        "<div><div class='title'>%s</div><div class='meta'>%s · 有效期 %s</div></div></div>"
        "<div class='body'><div class='bar'>%s</div><ul>%s</ul></div>"
        "<div class='foot'>来自「我的云盘」· 自己家的网盘，不花一分钱%s</div></div></body></html>"
    ) % (name, SHARE_CSS, SHARE_LOGO, name, meta, exp, zip_btn, "".join(rows), stats_line)


def share_error_html(msg):
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>分享不可用 · 我的云盘</title><style>%s</style></head><body>"
        "<div class='card'><div class='head'><div class='logo'>%s</div>"
        "<div><div class='title'>分享不可用</div><div class='meta'>%s</div></div></div>"
        "<div class='body'><p class='note'>这个链接可能已过期、被取消，或者分享的文件已经被删除。</p></div>"
        "<div class='foot'>来自「我的云盘」</div></div></body></html>"
    ) % (SHARE_CSS, SHARE_LOGO, html.escape(msg))


def guest_landing_html(guest, unlocked):
    label = html.escape(guest.get("label") or "访客手机")
    token = guest.get("token") or ""
    exp = ("永久有效" if not guest.get("expires_at")
           else time.strftime("%Y-%m-%d %H:%M", time.localtime(guest["expires_at"])))
    if not unlocked:
        body = ('<div class="body"><p class="note">这个备份邀请需要提取码。</p>'
                '<form method="POST" action="/u/%s/unlock" class="pwd">'
                '<input type="password" name="password" placeholder="请输入提取码" autofocus>'
                '<button class="btn" type="submit">进入</button></form></div>') % token
    else:
        body = ('<div class="body"><p class="note">点下面的按钮，把你的手机文件备份到这台云盘。</p>'
                '<div class="bar"><a class="btn" href="/u/%s/backup">开始备份</a></div></div>') % token
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>备份邀请 · 我的云盘</title><style>%s"
        ".pwd{display:flex;gap:8px;padding:6px 8px 14px}"
        ".pwd input{flex:1;height:40px;border:1px solid #d9e2ee;border-radius:9px;padding:0 12px;font-size:14px}"
        "</style></head><body>"
        "<div class='card'><div class='head'><div class='logo'>%s</div>"
        "<div><div class='title'>手机备份 · %s</div>"
        "<div class='meta'>别人发给你的备份邀请 · 有效期 %s</div></div></div>"
        "%s<div class='foot'>来自「我的云盘」· 备份到对方家里自己的云盘</div>"
        "</div></body></html>"
    ) % (SHARE_CSS, SHARE_LOGO, label, exp, body)


GUEST_PAGE_JS = r"""
var TOKEN = %s;
var SESSION = (function () {
  var d = new Date(), p = function (n) { return String(n).padStart(2, '0'); };
  return d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + '_' +
    p(d.getHours()) + p(d.getMinutes()) + p(d.getSeconds());
})();
var busy = false;
function fmt(n) {
  if (n < 1024) return n + ' B';
  var u = ['KB', 'MB', 'GB'], i = -1, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (v >= 10 ? v.toFixed(1) : v.toFixed(2)) + ' ' + u[i];
}
function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
async function refresh() {
  try {
    var r = await fetch('/u/' + TOKEN + '/list');
    var j = await r.json();
    var rows = [], total = 0, count = 0;
    (j.sessions || []).forEach(function (s) {
      (s.files || []).forEach(function (f) {
        total += f.size || 0; count++;
        rows.push('<li><a class="row" href="/u/' + TOKEN + '/file?rel=' + encodeURIComponent(f.rel) + '">' +
          '<span class="fname">' + (f.image ? '🖼️ ' : '📄 ') + esc(f.name) + '</span>' +
          '<span class="fsize">' + fmt(f.size || 0) + '</span><span class="fbtn">' + (f.image ? '查看' : '下载') + '</span></a></li>');
      });
    });
    document.getElementById('stat').textContent = count ? ('已备份 ' + count + ' 个文件 · 共 ' + fmt(total)) : '还没有备份文件';
    document.getElementById('list').innerHTML = rows.slice(0, 200).join('');
  } catch (e) {}
}
async function uploadOne(file) {
  var r = await fetch('/u/' + TOKEN + '/upload', {
    method: 'POST',
    headers: { 'X-File-Name': encodeURIComponent(file.name), 'X-Session': SESSION },
    body: file,
  });
  var j = await r.json().catch(function () { return {}; });
  if (!r.ok || j.ok === false) throw new Error(j.error || ('上传失败 ' + r.status));
  return j;
}
async function uploadMany(files) {
  if (busy) { alert('正在备份，请稍等'); return; }
  if (!files || !files.length) return;
  busy = true;
  var ok = 0, fail = 0;
  for (var i = 0; i < files.length; i++) {
    document.getElementById('stat').textContent = '正在备份 ' + (i + 1) + '/' + files.length + '：' + files[i].name;
    try { await uploadOne(files[i]); ok++; } catch (e) { fail++; }
  }
  busy = false;
  document.getElementById('stat').textContent = '完成：成功 ' + ok + ' 个' + (fail ? ('，失败 ' + fail + ' 个') : '');
  refresh();
}
"""


def guest_backup_html(guest):
    label = html.escape(guest.get("label") or "访客手机")
    token = guest.get("token") or ""
    js = GUEST_PAGE_JS % json.dumps(token)
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>手机备份 · 我的云盘</title><style>%s"
        ".bar input{display:none}"
        "</style></head><body>"
        "<div class='card'><div class='head'><div class='logo'>%s</div>"
        "<div><div class='title'>手机备份 · %s</div>"
        "<div class='meta'>选择手机里的照片或文件，就会备份到对方的云盘</div></div></div>"
        "<div class='body'>"
        "<div class='bar'>"
        "<a class='btn' id='btnFiles'>选择文件备份</a>"
        "<a class='btn' id='btnDir' style='background:#5b7bb2'>选择整个文件夹</a>"
        "<input type='file' id='pickFiles' multiple>"
        "<input type='file' id='pickDir' multiple webkitdirectory>"
        "</div>"
        "<p class='note' id='stat'>正在读取…</p>"
        "<ul id='list'></ul>"
        "<p class='note'>备份走局域网或公网传到对方家里的云盘，不上传任何第三方服务器。</p>"
        "</div>"
        "<div class='foot'>来自「我的云盘」· 只能看到你自己的上传</div>"
        "</div><script>%s"
        "document.getElementById('btnFiles').onclick = function () { document.getElementById('pickFiles').click(); };"
        "document.getElementById('btnDir').onclick = function () { document.getElementById('pickDir').click(); };"
        "document.getElementById('pickFiles').onchange = function () { uploadMany(this.files); this.value = ''; };"
        "document.getElementById('pickDir').onchange = function () { uploadMany(this.files); this.value = ''; };"
        "refresh();"
        "</script></body></html>"
    ) % (SHARE_CSS, SHARE_LOGO, label, js)


def backup_share_landing_html(share, device, snapshot, stats, total_bytes, unlocked):
    exp = ("永久有效" if not share.get("expires_at")
           else time.strftime("%Y-%m-%d %H:%M", time.localtime(share["expires_at"])))
    size_text = human_size(total_bytes)
    files = int((stats or {}).get("files") or 0)
    views = int(share.get("views") or 0)
    downloads = int(share.get("downloads") or 0)
    stats_bits = []
    if views:
        stats_bits.append("已被访问 %d 次" % views)
    if downloads:
        stats_bits.append("已下载 %d 次" % downloads)
    stats_line = (" · " + " · ".join(stats_bits)) if stats_bits else ""
    token = share.get("token") or ""
    if not unlocked:
        body = ('<div class="body"><p class="note">这个备份分享需要提取码，输入后查看。</p>'
                '<form method="POST" action="/b/%s/unlock" class="pwd">'
                '<input type="password" name="password" placeholder="请输入提取码" autofocus>'
                '<button class="btn" type="submit">进入</button></form></div>') % token
    else:
        body = ('<div class="body"><p class="note">点下面的按钮查看这份备份里的文件，可以直接下载。</p>'
                '<div class="bar"><a class="btn" href="/b/%s/browse">浏览备份</a></div></div>') % token
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>备份分享 · 我的云盘</title><style>%s"
        ".pwd{display:flex;gap:8px;padding:6px 8px 14px}"
        ".pwd input{flex:1;height:40px;border:1px solid #d9e2ee;border-radius:9px;padding:0 12px;font-size:14px}"
        "</style></head><body>"
        "<div class='card'><div class='head'><div class='logo'>%s</div>"
        "<div><div class='title'>手机备份 · %s</div>"
        "<div class='meta'>备份时间 %s · %d 个文件 · 共 %s · 有效期 %s</div></div></div>"
        "%s"
        "<div class='foot'>来自「我的云盘」· 自己家的网盘，不花一分钱%s</div>"
        "</div></body></html>"
    ) % (SHARE_CSS, SHARE_LOGO, html.escape(device), html.escape(snapshot),
         files, size_text, exp, body, stats_line)


def backup_share_browse_html(share, data, browse):
    device = html.escape(data.get("device") or "")
    prefix = data.get("path") or ""
    token = share.get("token") or ""
    entries = data.get("entries") or []
    stats = data.get("stats") or {}
    total = int(data.get("total") or 0)
    crumbs = ["<a class='crumb' href='/b/%s/browse'>全部</a>" % token]
    parts = prefix.split("/") if prefix else []
    acc = ""
    for idx, part in enumerate(parts):
        acc = part if not acc else acc + "/" + part
        if idx == len(parts) - 1:
            crumbs.append("<b>%s</b>" % html.escape(part))
        else:
            crumbs.append("<a class='crumb' href='/b/%s/browse?path=%s'>%s</a>"
                          % (token, urllib.parse.quote(acc), html.escape(part)))
    rows = []
    if prefix:
        parent = "/".join(parts[:-1])
        rows.append("<li><a class='row' href='/b/%s/browse%s'><span class='fname'>↩ 返回上一级</span>"
                    "<span class='fsize'></span><span class='fbtn'></span></a></li>"
                    % (token, ("?path=" + urllib.parse.quote(parent)) if parent else ""))
    for entry in entries:
        name = html.escape(entry.get("name") or "")
        if entry.get("is_dir"):
            full = (prefix + "/" if prefix else "") + entry.get("name")
            href = "/b/%s/browse?path=%s" % (token, urllib.parse.quote(full))
            rows.append("<li><a class='row' href='%s'><span class='fname'>📁 %s</span>"
                        "<span class='fsize'>%d 项</span><span class='fbtn'>打开</span></a></li>"
                        % (href, name, int(entry.get("count") or 0)))
        else:
            rel = entry.get("rel") or (prefix + "/" if prefix else "") + entry.get("name")
            href = "/b/%s/file?rel=%s" % (token, urllib.parse.quote(str(rel)))
            rows.append("<li><a class='row' href='%s'><span class='fname'>📄 %s</span>"
                        "<span class='fsize'>%s</span><span class='fbtn'>下载</span></a></li>"
                        % (href, name, human_size(entry.get("size") or 0)))
    if not rows:
        rows.append("<li style='padding:16px 8px;color:#9aa8bd'>空备份</li>")
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>备份文件 · 我的云盘</title><style>%s"
        ".crumb{color:#2563eb;text-decoration:none;font-size:12.5px}"
        ".crumbs{padding:14px 8px 2px;font-size:12.5px;color:#93a2b8}"
        "</style></head><body>"
        "<div class='card'><div class='head'><div class='logo'>%s</div>"
        "<div><div class='title'>%s 的备份</div>"
        "<div class='meta'>共 %d 个文件 · 快照 %s</div></div></div>"
        "<div class='body'><div class='crumbs'>%s</div><ul>%s</ul></div>"
        "<div class='foot'>来自「我的云盘」· 只读备份分享</div>"
        "</div></body></html>"
    ) % (SHARE_CSS, SHARE_LOGO, device, total, html.escape(share.get("snapshot") or ""),
         " / ".join(crumbs), "".join(rows))


def share_password_html(share, cookie_name):
    name = html.escape(share.get("name") or "文件")
    token = share.get("token") or ""
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>%s · 我的云盘</title><style>%s</style></head><body>"
        "<div class='card'><div class='head'><div class='logo'>%s</div>"
        "<div><div class='title'>%s</div><div class='meta'>这个分享需要提取码</div></div></div>"
        "<div class='body'><div style='padding:10px 8px'>"
        "<input id='pwd' type='password' placeholder='请输入提取码' style='width:100%%;height:42px;"
        "border:1px solid #d9e2ee;border-radius:9px;padding:0 12px;font-size:14px;outline:none'>"
        "<div id='err' style='color:#d23b3b;font-size:12.5px;min-height:18px;margin-top:8px'></div>"
        "<button class='btn' id='go' style='border:none;cursor:pointer'>打开分享</button>"
        "</div></div><div class='foot'>来自「我的云盘」</div></div>"
        "<script>"
        "const go=document.getElementById('go'),pwd=document.getElementById('pwd'),err=document.getElementById('err');"
        "async function submit(){err.textContent='';const r=await fetch('/s/%s/unlock',{method:'POST',"
        "headers:{'Content-Type':'application/json'},body:JSON.stringify({password:pwd.value})});"
        "const j=await r.json().catch(()=>({}));if(r.ok&&j.ok){location.reload()}else{err.textContent=(j&&j.error)||'提取码不对'}}"
        "go.onclick=submit;pwd.addEventListener('keydown',e=>{if(e.key==='Enter')submit()});pwd.focus();"
        "</script></body></html>"
    ) % (name, SHARE_CSS, SHARE_LOGO, name, token)


class Cloud:
    def __init__(self, root, name="我的云盘", auth=None):
        self._root = os.path.abspath(root)
        self._scope_root = None
        self.name = name
        self.auth = auth
        self._usage_lock = threading.Lock()
        self.shares_lock = threading.Lock()
        self.bshares_lock = threading.Lock()
        self._usage_cache = None
        self._usage_ts = 0
        self._meta_lock = threading.Lock()
        os.makedirs(self._root, exist_ok=True)
        os.makedirs(os.path.join(self._root, TRASH), exist_ok=True)
        self._cleanup_temp()

    @property
    def root(self):
        return self._scope_root or self._root

    def set_scope(self, rel):
        rel = (rel or "").strip("/")
        if not rel:
            self._scope_root = None
            return
        scope = os.path.abspath(os.path.join(self._root, rel))
        if not scope.startswith(self._root + os.sep) and scope != self._root:
            scope = self._root
        try:
            os.makedirs(scope, exist_ok=True)
        except OSError:
            pass
        self._scope_root = scope

    def _cleanup_temp(self):
        """清理 24 小时前残留的分片上传临时文件。"""
        cutoff = time.time() - 86400
        try:
            for base, dirs, files in os.walk(self.root):
                dirs[:] = [d for d in dirs if d != TRASH]
                for fn in files:
                    if not fn.startswith(".hcpart-"):
                        continue
                    fp = os.path.join(base, fn)
                    try:
                        if os.path.getmtime(fp) < cutoff:
                            os.remove(fp)
                    except OSError:
                        pass
        except Exception:
            pass

    # ---------- path ----------
    def safe(self, rel):
        rel = urllib.parse.unquote(rel or "").replace("\\", "/").strip()
        parts = [p for p in rel.split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts):
            raise ValueError("路径不合法")
        if parts and parts[0] == TRASH:
            raise ValueError("路径不合法")
        real = os.path.abspath(os.path.join(self.root, *parts))
        if real != self.root and not real.startswith(self.root + os.sep):
            raise ValueError("路径不合法")
        return real, "/".join(parts)

    def trash_root(self):
        return os.path.join(self.root, TRASH)

    def thumbnail(self, rel, width=160):
        """Optional image thumbnail using Pillow when available; returns (bytes, ctype) or None."""
        if Image is None:
            return None
        try:
            width = int(width)
        except (TypeError, ValueError):
            width = 160
        width = max(48, min(480, width))
        abs_p, _rel_norm = self.safe(rel)
        if not os.path.isfile(abs_p):
            raise ValueError("文件不存在")
        try:
            st = os.stat(abs_p)
        except OSError:
            return None
        key = hashlib.sha1(("%s|%d|%d|%d|v1" % (
            abs_p, st.st_size, getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)), width
        )).encode("utf-8", "ignore")).hexdigest()
        cache_dir = os.path.join(tempfile.gettempdir(), "homecloud-thumbs")
        cache_path = os.path.join(cache_dir, key + ".jpg")
        try:
            if os.path.isfile(cache_path):
                with open(cache_path, "rb") as f:
                    return f.read(), "image/jpeg"
        except OSError:
            pass
        try:
            os.makedirs(cache_dir, exist_ok=True)
            with Image.open(abs_p) as im:
                if ImageOps is not None:
                    try:
                        im = ImageOps.exif_transpose(im)
                    except Exception:
                        pass
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                im.thumbnail((width, width), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=82, optimize=True)
                data = buf.getvalue()
            tmp = cache_path + ".%d.part" % os.getpid()
            with open(tmp, "wb") as f:
                f.write(data)
            try:
                os.replace(tmp, cache_path)
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            return data, "image/jpeg"
        except Exception:
            return None

    # ---------- read ----------
    def list_dir(self, rel):
        abs_dir, rel_dir = self.safe(rel)
        if not os.path.isdir(abs_dir):
            raise ValueError("文件夹不存在")
        entries = []
        try:
            names = os.listdir(abs_dir)
        except OSError as e:
            raise ValueError("无法读取文件夹：%s" % e)
        for name in names:
            if name in (TRASH, SHARES_FILE, BSHARES_FILE, GUESTS_FILE,
                        FAVORITES_FILE, RECENT_FILE, VERSIONS):
                continue
            if name.startswith(".hcpart-"):
                continue
            p = os.path.join(abs_dir, name)
            try:
                is_dir = os.path.isdir(p)
            except OSError:
                is_dir = False
            entries.append(entry_of(p, name, is_dir))
        entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
        return rel_dir, entries

    def search(self, keyword):
        keyword = (keyword or "").strip()
        if not keyword:
            return []
        kw = keyword.lower()
        results = []
        seen = set()
        scanned = 0
        content_files = 0
        content_bytes = 0
        skip_names = (TRASH, SHARES_FILE, BSHARES_FILE, GUESTS_FILE,
                      FAVORITES_FILE, RECENT_FILE, VERSIONS)
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in (TRASH, VERSIONS) and not d.startswith(".hcpart-")]
            rel_base = os.path.relpath(base, self.root)
            rel_base = "" if rel_base == "." else rel_base.replace(os.sep, "/")
            for name in dirs + files:
                if name in skip_names:
                    continue
                if kw in name.lower():
                    abs_p = os.path.join(base, name)
                    e = entry_of(abs_p, name, name in dirs)
                    rel_norm = (rel_base + "/" + name) if rel_base else name
                    e["path"] = rel_norm
                    e["dir"] = rel_base
                    e["match"] = "name"
                    results.append(e)
                    seen.add(rel_norm)
                    if len(results) >= 300:
                        return self._sort_search(results)
            for name in files:
                if content_files >= 800 or content_bytes >= 64 * 1024 * 1024:
                    break
                if name in skip_names:
                    continue
                ext = ext_of(name)
                if ext not in TEXT_EXT:
                    continue
                rel_norm = (rel_base + "/" + name) if rel_base else name
                if rel_norm in seen:
                    continue
                abs_p = os.path.join(base, name)
                try:
                    sz = os.path.getsize(abs_p)
                    if sz > 2 * 1024 * 1024:
                        continue
                    with open(abs_p, "rb") as f:
                        raw = f.read(2 * 1024 * 1024 + 1)
                except OSError:
                    continue
                if b"\x00" in raw or len(raw) > 2 * 1024 * 1024:
                    continue
                content_files += 1
                content_bytes += len(raw)
                text = raw.decode("utf-8", "ignore")
                idx = text.lower().find(kw)
                if idx >= 0:
                    start = max(0, idx - 24)
                    end = min(len(text), idx + len(keyword) + 48)
                    snippet = re.sub(r"\s+", " ", text[start:end]).strip()
                    e = entry_of(abs_p, name, False)
                    e["path"] = rel_norm
                    e["dir"] = rel_base
                    e["match"] = "content"
                    e["snippet"] = snippet
                    results.append(e)
                    if len(results) >= 300:
                        break
            scanned += len(dirs) + len(files)
            if scanned > 60000 or len(results) >= 300:
                break
        return self._sort_search(results)

    @staticmethod
    def _sort_search(results):
        results.sort(key=lambda e: (0 if e.get("match") == "name" else 1, -e["mtime"]))
        return results

    def collect(self, kind):
        """按类型收集整个云盘里的文件（图片/视频/文档/音频）。"""
        results = []
        scanned = 0
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in (TRASH, VERSIONS) and not d.startswith(".hcpart-")]
            rel_base = os.path.relpath(base, self.root)
            rel_base = "" if rel_base == "." else rel_base.replace(os.sep, "/")
            for name in files:
                if name == SHARES_FILE:
                    continue
                if classify(name, False) != kind:
                    continue
                abs_p = os.path.join(base, name)
                e = entry_of(abs_p, name, False)
                e["path"] = (rel_base + "/" + name) if rel_base else name
                e["dir"] = rel_base
                results.append(e)
                if len(results) >= 800:
                    results.sort(key=lambda x: x["mtime"], reverse=True)
                    return results
            scanned += len(files)
            if scanned > 80000:
                break
        results.sort(key=lambda x: x["mtime"], reverse=True)
        return results

    def usage(self):
        with self._usage_lock:
            if self._usage_cache and time.time() - self._usage_ts < 30:
                return self._usage_cache
            used, trash_size, files, dirs = 0, 0, 0, 0
            for base, ds, fs in os.walk(self.root):
                if base.startswith(self.trash_root()):
                    for f in fs:
                        try:
                            trash_size += os.path.getsize(os.path.join(base, f))
                        except OSError:
                            pass
                    continue
                for d in ds:
                    if not d.startswith(".hcpart-"):
                        dirs += 1
                for f in fs:
                    if f.startswith(".hcpart-") or f == SHARES_FILE:
                        continue
                    try:
                        used += os.path.getsize(os.path.join(base, f))
                        files += 1
                    except OSError:
                        pass
            du = shutil.disk_usage(self.root)
            self._usage_cache = {
                "used": used, "files": files, "dirs": dirs,
                "trash": trash_size, "total": du.total, "free": du.free,
            }
            self._usage_ts = time.time()
            return self._usage_cache

    # ---------- write ----------
    def dedupe(self, dir_abs, name):
        dest = os.path.join(dir_abs, name)
        if not os.path.exists(dest):
            return dest
        base, ext = os.path.splitext(name)
        i = 1
        while True:
            cand = os.path.join(dir_abs, "%s (%d)%s" % (base, i, ext))
            if not os.path.exists(cand):
                return cand
            i += 1

    def make_dir(self, rel_dir, name):
        name = safe_name(name)
        abs_dir, _ = self.safe(rel_dir)
        if not os.path.isdir(abs_dir):
            raise ValueError("当前位置不存在")
        target = os.path.join(abs_dir, name)
        if os.path.exists(target):
            raise ValueError("已有同名文件或文件夹")
        os.makedirs(target)
        return name

    def rename(self, rel, new_name):
        new_name = safe_name(new_name)
        abs_p, _ = self.safe(rel)
        if not os.path.exists(abs_p):
            raise ValueError("文件不存在")
        if abs_p == self.root:
            raise ValueError("不能重命名根目录")
        parent = os.path.dirname(abs_p)
        target = os.path.join(parent, new_name)
        if os.path.abspath(target) == abs_p:
            return new_name
        if os.path.exists(target):
            raise ValueError("已有同名文件或文件夹")
        os.rename(abs_p, target)
        return new_name

    def delete_many(self, rels):
        moved = 0
        for rel in rels:
            abs_p, rel_norm = self.safe(rel)
            if not os.path.exists(abs_p) or abs_p == self.root:
                continue
            tid = uuid.uuid4().hex
            tdir = os.path.join(self.trash_root(), tid)
            os.makedirs(tdir, exist_ok=True)
            try:
                meta = {
                    "id": tid,
                    "orig": rel_norm,
                    "name": os.path.basename(abs_p),
                    "is_dir": os.path.isdir(abs_p),
                    "size": 0 if os.path.isdir(abs_p) else os.path.getsize(abs_p),
                    "deleted_at": int(time.time()),
                }
                shutil.move(abs_p, os.path.join(tdir, "item"))
                with open(os.path.join(tdir, "meta.json"), "w", encoding="utf-8") as f:
                    json.dump(meta, f, ensure_ascii=False)
                moved += 1
            except OSError as e:
                shutil.rmtree(tdir, ignore_errors=True)
                raise ValueError("删除失败：%s" % e)
        self._usage_cache = None
        return moved

    def transfer_many(self, rels, dest_rel, mode="copy"):
        """把文件/文件夹复制或移动到目标文件夹；重名自动编号，逐个校验后执行。"""
        if mode not in ("copy", "move"):
            raise ValueError("操作不支持")
        dest_abs, _dest_norm = self.safe(dest_rel)
        if not os.path.isdir(dest_abs):
            raise ValueError("目标文件夹不存在")
        items = []
        seen = set()
        for rel in rels:
            abs_p, rel_norm = self.safe(rel)
            if not rel_norm:
                raise ValueError("不能复制或移动云盘根目录")
            if rel_norm in seen:
                continue
            seen.add(rel_norm)
            if not os.path.exists(abs_p):
                raise ValueError("文件不存在：" + rel_norm)
            if dest_abs == abs_p or dest_abs.startswith(abs_p + os.sep):
                raise ValueError("不能把文件夹复制或移动到它自己里面")
            if mode == "move" and os.path.dirname(abs_p) == dest_abs:
                continue
            items.append((abs_p, rel_norm))
        # 同时选中父文件夹和里面的子项时，只处理父文件夹（先按层级浅到深排序）
        items.sort(key=lambda pair: pair[1].count("/"))
        kept, tops = [], []
        for abs_p, rel_norm in items:
            if any(rel_norm.startswith(t + "/") for t in tops):
                continue
            tops.append(rel_norm)
            kept.append(abs_p)
        n = 0
        for abs_p in kept:
            target = self.dedupe(dest_abs, os.path.basename(abs_p))
            try:
                if mode == "move":
                    shutil.move(abs_p, target)
                elif os.path.isdir(abs_p) and not os.path.islink(abs_p):
                    shutil.copytree(abs_p, target, symlinks=True)
                else:
                    shutil.copy2(abs_p, target, follow_symlinks=False)
                n += 1
            except Exception as e:
                if mode == "copy":
                    try:
                        if os.path.isdir(target) and not os.path.islink(target):
                            shutil.rmtree(target, ignore_errors=True)
                        elif os.path.exists(target):
                            os.remove(target)
                    except Exception:
                        pass
                self._usage_cache = None
                prefix = ("已处理 %d 项后失败：" % n) if n else ""
                raise ValueError(prefix + str(e))
        self._usage_cache = None
        return n

    def trash_items(self):
        items = []
        troot = self.trash_root()
        for tid in os.listdir(troot):
            tdir = os.path.join(troot, tid)
            meta_p = os.path.join(tdir, "meta.json")
            if not os.path.isdir(tdir) or not os.path.exists(meta_p):
                continue
            try:
                with open(meta_p, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                continue
            meta.setdefault("name", "未命名")
            meta.setdefault("size", 0)
            meta.setdefault("is_dir", False)
            meta.setdefault("deleted_at", 0)
            meta["kind"] = classify(meta["name"], meta["is_dir"])
            meta["mtime"] = meta["deleted_at"]
            items.append(meta)
        items.sort(key=lambda m: m.get("deleted_at", 0), reverse=True)
        return items

    def trash_restore(self, ids):
        restored = 0
        for tid in ids:
            if not re.fullmatch(r"[0-9a-f]{32}", str(tid)):
                continue
            tdir = os.path.join(self.trash_root(), tid)
            meta_p = os.path.join(tdir, "meta.json")
            if not os.path.exists(meta_p):
                continue
            with open(meta_p, "r", encoding="utf-8") as f:
                meta = json.load(f)
            orig = meta.get("orig") or ""
            try:
                target, _ = self.safe(orig)
            except ValueError:
                target = os.path.join(self.root, meta.get("name") or "已恢复文件")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if os.path.exists(target):
                target = self.dedupe(os.path.dirname(target), os.path.basename(target))
            shutil.move(os.path.join(tdir, "item"), target)
            shutil.rmtree(tdir, ignore_errors=True)
            restored += 1
        self._usage_cache = None
        return restored

    def trash_purge(self, ids):
        n = 0
        for tid in ids:
            if not re.fullmatch(r"[0-9a-f]{32}", str(tid)):
                continue
            tdir = os.path.join(self.trash_root(), tid)
            if os.path.isdir(tdir):
                shutil.rmtree(tdir, ignore_errors=True)
                n += 1
        self._usage_cache = None
        return n

    def trash_empty(self):
        troot = self.trash_root()
        for tid in os.listdir(troot):
            shutil.rmtree(os.path.join(troot, tid), ignore_errors=True)
        self._usage_cache = None

    # ---------- 收藏 / 最近访问 / 文本 / 版本 / 重复文件 ----------
    def _meta_load(self, filename):
        p = os.path.join(self.root, filename)
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _meta_save(self, filename, data):
        p = os.path.join(self.root, filename)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)

    def favorites_list(self):
        out = []
        for it in self._meta_load(FAVORITES_FILE):
            rel = str(it.get("path") or "")
            try:
                abs_p, rel_norm = self.safe(rel)
            except ValueError:
                continue
            if not rel_norm or not os.path.exists(abs_p):
                continue
            e = entry_of(abs_p, os.path.basename(abs_p), os.path.isdir(abs_p))
            e["path"] = rel_norm
            e["dir"] = "/".join(rel_norm.split("/")[:-1])
            e["favorited"] = True
            e["favorited_at"] = int(it.get("at") or 0)
            out.append(e)
        out.sort(key=lambda e: e.get("favorited_at", 0), reverse=True)
        return out

    def favorite_set(self, rel, action="toggle"):
        abs_p, rel_norm = self.safe(rel)
        if not rel_norm or not os.path.exists(abs_p):
            raise ValueError("文件不存在")
        with self._meta_lock:
            data = self._meta_load(FAVORITES_FILE)
            exists = any(x.get("path") == rel_norm for x in data if isinstance(x, dict))
            if action == "remove" or (action == "toggle" and exists):
                data = [x for x in data if x.get("path") != rel_norm]
                favorited = False
            else:
                data = [x for x in data if x.get("path") != rel_norm]
                data.insert(0, {"path": rel_norm, "at": int(time.time())})
                data = data[:200]
                favorited = True
            self._meta_save(FAVORITES_FILE, data)
        return {"favorited": favorited, "favorites": self.favorites_list()}

    def recent_touch(self, rel):
        abs_p, rel_norm = self.safe(rel)
        if not rel_norm or not os.path.exists(abs_p):
            raise ValueError("文件不存在")
        with self._meta_lock:
            data = self._meta_load(RECENT_FILE)
            data = [x for x in data if x.get("path") != rel_norm]
            data.insert(0, {"path": rel_norm, "at": int(time.time())})
            self._meta_save(RECENT_FILE, data[:50])
        return {"ok": True}

    def recent_list(self):
        out = []
        for it in self._meta_load(RECENT_FILE):
            rel = str(it.get("path") or "")
            try:
                abs_p, rel_norm = self.safe(rel)
            except ValueError:
                continue
            if not rel_norm or not os.path.exists(abs_p):
                continue
            e = entry_of(abs_p, os.path.basename(abs_p), os.path.isdir(abs_p))
            e["path"] = rel_norm
            e["dir"] = "/".join(rel_norm.split("/")[:-1])
            e["accessed_at"] = int(it.get("at") or 0)
            out.append(e)
        out.sort(key=lambda e: e.get("accessed_at", 0), reverse=True)
        return out

    def make_dirs(self, rel):
        _abs_p, rel_norm = self.safe(rel)
        if not rel_norm:
            return ""
        cur = self.root
        for part in rel_norm.split("/"):
            cur = os.path.join(cur, part)
            if os.path.exists(cur):
                if not os.path.isdir(cur):
                    raise ValueError("路径里有同名文件：" + part)
            else:
                os.makedirs(cur)
        return rel_norm

    def read_text(self, rel):
        abs_p, rel_norm = self.safe(rel)
        if not os.path.isfile(abs_p):
            raise ValueError("文件不存在")
        if ext_of(os.path.basename(abs_p)) not in TEXT_EXT:
            raise ValueError("这个类型不支持在线编辑")
        size = os.path.getsize(abs_p)
        if size > 2 * 1024 * 1024:
            raise ValueError("文件太大（最多 2MB）")
        with open(abs_p, "rb") as f:
            raw = f.read()
        if b"\x00" in raw:
            raise ValueError("看起来是二进制文件，不能当文本编辑")
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("不是 UTF-8 文本，不能在线编辑")
        return {"path": rel_norm, "content": content, "size": size,
                "mtime": int(os.path.getmtime(abs_p))}

    def save_text(self, rel, content):
        abs_p, rel_norm = self.safe(rel)
        if not os.path.isfile(abs_p):
            raise ValueError("在线编辑只支持已存在的文本文件")
        if ext_of(os.path.basename(abs_p)) not in TEXT_EXT:
            raise ValueError("这个类型不支持在线编辑")
        if not isinstance(content, str):
            content = str(content or "")
        raw = content.encode("utf-8")
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("内容太大（最多 2MB）")
        self.save_version(rel_norm, "在线编辑前")
        tmp = abs_p + ".hcpart-edit-" + uuid.uuid4().hex
        try:
            with open(tmp, "wb") as f:
                f.write(raw)
            try:
                shutil.copymode(abs_p, tmp)
            except OSError:
                pass
            os.replace(tmp, abs_p)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        self._usage_cache = None
        e = entry_of(abs_p, os.path.basename(abs_p), False)
        e["path"] = rel_norm
        return e

    def _version_dir(self, rel_norm):
        return os.path.join(self.root, VERSIONS, hashlib.sha1(rel_norm.encode("utf-8")).hexdigest())

    def save_version(self, rel, reason=""):
        abs_p, rel_norm = self.safe(rel)
        if not os.path.isfile(abs_p):
            return 0
        vdir = self._version_dir(rel_norm)
        os.makedirs(vdir, exist_ok=True)
        vid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        shutil.copy2(abs_p, os.path.join(vdir, vid))
        meta_p = os.path.join(vdir, "meta.json")
        try:
            with open(meta_p, "r", encoding="utf-8") as f:
                meta = json.load(f)
            if not isinstance(meta, list):
                meta = []
        except Exception:
            meta = []
        meta.insert(0, {"id": vid, "name": os.path.basename(abs_p), "rel": rel_norm,
                        "size": os.path.getsize(abs_p), "mtime": int(os.path.getmtime(abs_p)),
                        "saved_at": int(time.time()), "reason": reason or "保存前"})
        for old in meta[20:]:
            try:
                os.remove(os.path.join(vdir, str(old.get("id"))))
            except OSError:
                pass
        meta = meta[:20]
        with open(meta_p, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        return len(meta)

    def list_versions(self, rel):
        _abs_p, rel_norm = self.safe(rel)
        vdir = self._version_dir(rel_norm)
        try:
            with open(os.path.join(vdir, "meta.json"), "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = []
        if not isinstance(meta, list):
            meta = []
        return [m for m in meta if isinstance(m, dict)
                and os.path.isfile(os.path.join(vdir, str(m.get("id"))))]

    def version_file(self, rel, vid):
        _abs_p, rel_norm = self.safe(rel)
        vid = str(vid or "")
        if not re.fullmatch(r"[0-9A-Za-z._-]{6,80}", vid):
            raise ValueError("版本号不合法")
        p = os.path.join(self._version_dir(rel_norm), vid)
        if not os.path.isfile(p):
            raise ValueError("历史版本不存在")
        return p

    def restore_version(self, rel, vid):
        abs_p, rel_norm = self.safe(rel)
        src = self.version_file(rel_norm, vid)
        if os.path.isfile(abs_p):
            self.save_version(rel_norm, "恢复历史版本前")
        tmp = abs_p + ".hcpart-restore-" + uuid.uuid4().hex
        os.makedirs(os.path.dirname(abs_p), exist_ok=True)
        shutil.copy2(src, tmp)
        os.replace(tmp, abs_p)
        self._usage_cache = None
        e = entry_of(abs_p, os.path.basename(abs_p), False)
        e["path"] = rel_norm
        return e

    def find_duplicates(self, max_files=30000):
        by_size = {}
        scanned = 0
        skip_names = (SHARES_FILE, BSHARES_FILE, GUESTS_FILE, FAVORITES_FILE, RECENT_FILE)
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in (TRASH, VERSIONS) and not d.startswith(".hcpart-")]
            rel_base = os.path.relpath(base, self.root)
            rel_base = "" if rel_base == "." else rel_base.replace(os.sep, "/")
            for name in files:
                if name in skip_names:
                    continue
                p = os.path.join(base, name)
                try:
                    if os.path.islink(p):
                        continue
                    st = os.stat(p)
                except OSError:
                    continue
                if st.st_size <= 0:
                    continue
                rel_norm = (rel_base + "/" + name) if rel_base else name
                by_size.setdefault(st.st_size, []).append((rel_norm, p, int(st.st_mtime)))
                scanned += 1
                if scanned >= max_files:
                    break
            if scanned >= max_files:
                break
        groups = []
        total_wasted = 0
        for size, items in by_size.items():
            if len(items) < 2:
                continue
            by_hash = {}
            for rel_norm, p, mtime in items:
                try:
                    h = hashlib.sha1()
                    with open(p, "rb") as f:
                        for chunk in iter(lambda: f.read(1 << 20), b""):
                            h.update(chunk)
                    digest = h.hexdigest()
                except OSError:
                    continue
                by_hash.setdefault(digest, []).append({
                    "path": rel_norm, "name": os.path.basename(p),
                    "dir": "/".join(rel_norm.split("/")[:-1]),
                    "size": size, "mtime": mtime})
            for digest, arr in by_hash.items():
                if len(arr) >= 2:
                    wasted = size * (len(arr) - 1)
                    groups.append({"hash": digest, "size": size, "count": len(arr),
                                   "wasted": wasted, "files": arr})
                    total_wasted += wasted
        groups.sort(key=lambda g: (-g["wasted"], -g["size"]))
        return {"groups": groups[:100], "total_groups": len(groups),
                "total_wasted": total_wasted, "scanned": scanned}

    def purge_old_trash(self, days):
        """清理超过 days 天的回收站条目（管理员和每个用户的 .trash 都清）。"""
        try:
            days = max(1, int(days))
        except (TypeError, ValueError):
            return 0
        cutoff = time.time() - days * 86400
        roots = [self._root]
        try:
            auth = self.auth
            if auth is not None:
                for u in auth.list_users():
                    rel = str(u.get("root") or "")
                    p = os.path.abspath(os.path.join(self._root, rel))
                    if (p == self._root or p.startswith(self._root + os.sep)) and p not in roots:
                        roots.append(p)
        except Exception:
            pass
        removed = 0
        for base in roots:
            troot = os.path.join(base, TRASH)
            if not os.path.isdir(troot):
                continue
            try:
                names = os.listdir(troot)
            except OSError:
                continue
            for tid in names:
                tdir = os.path.join(troot, tid)
                if not os.path.isdir(tdir):
                    continue
                deleted_at = 0
                try:
                    with open(os.path.join(tdir, "meta.json"), "r", encoding="utf-8") as f:
                        deleted_at = int((json.load(f) or {}).get("deleted_at") or 0)
                except Exception:
                    try:
                        deleted_at = int(os.path.getmtime(tdir))
                    except OSError:
                        continue
                if deleted_at and deleted_at < cutoff:
                    shutil.rmtree(tdir, ignore_errors=True)
                    removed += 1
        if removed:
            self._usage_cache = None
        return removed

    # ---------- 分享 ----------
    def shares_path(self):
        return os.path.join(self.root, SHARES_FILE)

    def _load_shares(self):
        p = self.shares_path()
        if not os.path.exists(p):
            return {}
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_shares(self, shares):
        p = self.shares_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(shares, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)

    # ---------- 备份分享（只读） ----------
    def bshares_path(self):
        return os.path.join(self.root, BSHARES_FILE)

    def _load_bshares(self):
        p = self.bshares_path()
        if not os.path.exists(p):
            return {}
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_bshares(self, shares):
        p = self.bshares_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(shares, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)

    def create_backup_share(self, snapshot, device, hours=0, password="", max_downloads=0):
        try:
            hours = float(hours or 0)
        except (TypeError, ValueError):
            hours = 0
        now = int(time.time())
        token = uuid.uuid4().hex
        rec = {"token": token, "snapshot": str(snapshot), "device": str(device),
               "created_at": now,
               "expires_at": (now + int(hours * 3600)) if hours > 0 else 0,
               "views": 0, "downloads": 0,
               "max_downloads": int(max_downloads or 0)}
        password = (password or "").strip()
        if password:
            salt = secrets.token_hex(16)
            rec["pass_salt"] = salt
            rec["pass_hash"] = _hash_password(password, salt)
        with self.bshares_lock:
            shares = self._load_bshares()
            shares[token] = rec
            self._save_bshares(shares)
        return rec

    def list_backup_shares(self):
        with self.bshares_lock:
            shares = self._load_bshares()
        out = []
        now = time.time()
        for token, rec in shares.items():
            item = {k: rec.get(k) for k in
                    ("token", "snapshot", "device", "created_at", "expires_at",
                     "views", "downloads", "max_downloads")}
            item["has_password"] = bool(rec.get("pass_hash"))
            item["expired"] = bool(rec.get("expires_at") and rec["expires_at"] < now)
            out.append(item)
        out.sort(key=lambda x: -int(x.get("created_at") or 0))
        return out

    def get_backup_share(self, token):
        with self.bshares_lock:
            rec = self._load_bshares().get(token)
        if not rec:
            return None
        if rec.get("expires_at") and rec["expires_at"] < time.time():
            return None
        return rec

    def delete_backup_share(self, token):
        with self.bshares_lock:
            shares = self._load_bshares()
            if token not in shares:
                return False
            shares.pop(token, None)
            self._save_bshares(shares)
        return True

    # ---------- 访客备份邀请（别人把自己的东西备份到我这里） ----------
    def guests_path(self):
        return os.path.join(self.root, GUESTS_FILE)

    def _load_guests(self):
        p = self.guests_path()
        if not os.path.exists(p):
            return {}
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_guests(self, items):
        p = self.guests_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)

    def create_guest(self, label="", hours=0, password=""):
        try:
            hours = float(hours or 0)
        except (TypeError, ValueError):
            hours = 0
        now = int(time.time())
        token = uuid.uuid4().hex
        rec = {"token": token, "label": (label or "访客手机")[:40],
               "created_at": now,
               "expires_at": (now + int(hours * 3600)) if hours > 0 else 0,
               "uploads": 0, "bytes": 0}
        password = (password or "").strip()
        if password:
            salt = secrets.token_hex(16)
            rec["pass_salt"] = salt
            rec["pass_hash"] = _hash_password(password, salt)
        with self.shares_lock:
            items = self._load_guests()
            items[token] = rec
            self._save_guests(items)
        return rec

    def list_guests(self):
        with self.shares_lock:
            items = self._load_guests()
        now = time.time()
        out = []
        for token, rec in items.items():
            item = {k: rec.get(k) for k in
                    ("token", "label", "created_at", "expires_at", "uploads", "bytes")}
            item["has_password"] = bool(rec.get("pass_hash"))
            item["expired"] = bool(rec.get("expires_at") and rec["expires_at"] < now)
            base = os.path.join(self.root, GUEST_DIR, token)
            used = 0
            if os.path.isdir(base):
                for dp, _dn, fn in os.walk(base):
                    for f in fn:
                        if f == "manifest.json":
                            continue
                        try:
                            used += os.path.getsize(os.path.join(dp, f))
                        except OSError:
                            pass
            item["stored_bytes"] = used
            out.append(item)
        out.sort(key=lambda x: -int(x.get("created_at") or 0))
        return out

    def get_guest(self, token):
        with self.shares_lock:
            rec = self._load_guests().get(token)
        if not rec:
            return None
        if rec.get("expires_at") and rec["expires_at"] < time.time():
            return None
        return rec

    def delete_guest(self, token):
        with self.shares_lock:
            items = self._load_guests()
            if token not in items:
                return False
            items.pop(token, None)
            self._save_guests(items)
        return True

    def bump_guest(self, token, uploads=1, nbytes=0):
        with self.shares_lock:
            items = self._load_guests()
            rec = items.get(token)
            if not rec:
                return
            rec["uploads"] = int(rec.get("uploads") or 0) + int(uploads)
            rec["bytes"] = int(rec.get("bytes") or 0) + int(nbytes or 0)
            self._save_guests(items)

    def bump_backup_share(self, token, kind="views"):
        with self.bshares_lock:
            shares = self._load_bshares()
            rec = shares.get(token)
            if not rec:
                return
            rec[kind] = int(rec.get(kind) or 0) + 1
            self._save_bshares(shares)

    def create_share(self, rel, hours=0, owner="_owner", password="", max_downloads=0):
        abs_p, rel_norm = self.safe(rel)
        if not os.path.exists(abs_p):
            raise ValueError("文件不存在")
        if abs_p == self.root:
            raise ValueError("不能分享整个云盘根目录")
        try:
            hours = float(hours or 0)
        except (TypeError, ValueError):
            hours = 0
        now = int(time.time())
        token = uuid.uuid4().hex
        rec = {
            "token": token,
            "path": rel_norm,
            "name": os.path.basename(abs_p) or rel_norm,
            "is_dir": os.path.isdir(abs_p),
            "size": 0 if os.path.isdir(abs_p) else os.path.getsize(abs_p),
            "created_at": now,
            "expires_at": (now + int(hours * 3600)) if hours > 0 else 0,
            "downloads": 0,
            "owner": owner,
            "max_downloads": int(max_downloads or 0),
        }
        password = (password or "").strip()
        if password:
            salt = secrets.token_hex(16)
            rec["pass_salt"] = salt
            rec["pass_hash"] = _hash_password(password, salt)
        with self.shares_lock:
            shares = self._load_shares()
            shares[token] = rec
            self._save_shares(shares)
        return rec

    def list_shares(self):
        with self.shares_lock:
            shares = self._load_shares()
        out = []
        now = time.time()
        for token, rec in shares.items():
            r = dict(rec)
            r["token"] = token
            r["url"] = "/s/" + token
            r["expired"] = bool(r.get("expires_at") and r["expires_at"] < now)
            r["kind"] = classify(r.get("name") or "", bool(r.get("is_dir")))
            r["ext"] = ext_of(r.get("name") or "")
            r.pop("pass_salt", None)
            if r.pop("pass_hash", None):
                r["has_password"] = True
            out.append(r)
        out.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return out

    def delete_share(self, token):
        with self.shares_lock:
            shares = self._load_shares()
            if token not in shares:
                return False
            shares.pop(token, None)
            self._save_shares(shares)
        return True

    def get_share(self, token):
        with self.shares_lock:
            shares = self._load_shares()
        r = shares.get(token)
        if not r:
            return None
        if r.get("expires_at") and r["expires_at"] < time.time():
            return None
        return r

    def dir_size(self, rel):
        abs_p, _ = self.safe(rel)
        if not os.path.isdir(abs_p):
            return None
        now = time.time()
        cache = getattr(self, "_dirsize_cache", None)
        if cache is None:
            cache = {}
            self._dirsize_cache = cache
        hit = cache.get(abs_p)
        if hit and now - hit[1] < 60:
            return hit[0]
        total = 0
        files = 0
        for root, dirs, fs in os.walk(abs_p):
            dirs[:] = [d for d in dirs if d != TRASH and not d.startswith(".hcpart")]
            for fn in fs:
                if fn.startswith(".hcpart-"):
                    continue
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                    files += 1
                except OSError:
                    pass
        info = {"size": total, "files": files}
        cache[abs_p] = (info, now)
        if len(cache) > 300:
            self._dirsize_cache = {}
        return info

    def share_abs(self, share):
        return self.safe(share.get("path") or "")[0]

    def share_files(self, share, limit=500):
        base = self.share_abs(share)
        if not os.path.isdir(base):
            return [("", share.get("name") or "", share.get("size") or 0)]
        out = []
        for root, dirs, files in os.walk(base):
            dirs.sort()
            for fn in sorted(files):
                fp = os.path.join(root, fn)
                rel = os.path.relpath(fp, base).replace(os.sep, "/")
                try:
                    sz = os.path.getsize(fp)
                except OSError:
                    sz = 0
                out.append((rel, fn, sz))
                if len(out) >= limit:
                    return out
        return out

    def record_share_access(self, token, kind, ip="", ua=""):
        with self.shares_lock:
            shares = self._load_shares()
            rec = shares.get(token)
            if not rec:
                return
            now = int(time.time())
            if kind == "download":
                rec["downloads"] = int(rec.get("downloads", 0)) + 1
            elif kind == "view":
                rec["views"] = int(rec.get("views", 0)) + 1
            rec["last_access"] = now
            accesses = rec.get("accesses")
            if not isinstance(accesses, list):
                accesses = []
            accesses.append({"at": now, "kind": kind, "ip": str(ip or "")[:45],
                             "ua": str(ua or "")[:100]})
            rec["accesses"] = accesses[-300:]
            self._save_shares(shares)

    def bump_share_download(self, token, ip="", ua=""):
        self.record_share_access(token, "download", ip, ua)

    @staticmethod
    def mask_ip(ip):
        ip = str(ip or "")
        if not ip:
            return ""
        if ":" in ip:
            parts = ip.split(":")
            return ":".join(parts[:3]) + ":…"
        parts = ip.split(".")
        if len(parts) == 4:
            return ".".join(parts[:3]) + ".*"
        return ip

    def share_stats(self, share):
        accesses = []
        for item in (share.get("accesses") or [])[-30:]:
            accesses.append({"at": item.get("at") or 0,
                             "kind": item.get("kind") or "",
                             "ip": self.mask_ip(item.get("ip")),
                             "ua": str(item.get("ua") or "")[:60]})
        daily = []
        now = time.time()
        for i in range(13, -1, -1):
            day = time.strftime("%Y-%m-%d", time.localtime(now - i * 86400))
            daily.append({"date": day, "views": 0, "downloads": 0})
        byday = {item["date"]: item for item in daily}
        for raw in (share.get("accesses") or []):
            day = time.strftime("%Y-%m-%d", time.localtime(raw.get("at") or 0))
            if day in byday:
                if raw.get("kind") == "download":
                    byday[day]["downloads"] += 1
                else:
                    byday[day]["views"] += 1
        return {"views": int(share.get("views") or 0),
                "downloads": int(share.get("downloads") or 0),
                "last_access": share.get("last_access") or 0,
                "accesses": accesses,
                "daily": daily}

    def zip_dir(self, rel):
        abs_p, rel_norm = self.safe(rel)
        if not os.path.isdir(abs_p):
            return None
        tmp = tempfile.NamedTemporaryFile(prefix="homecloud-", suffix=".zip", delete=False)
        tmp.close()
        with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            base = abs_p
            for root, dirs, files in os.walk(base):
                dirs[:] = [d for d in dirs if d != TRASH]
                for d in dirs:
                    dp = os.path.join(root, d)
                    z.writestr(os.path.relpath(dp, base).replace(os.sep, "/") + "/", "")
                for fn in files:
                    if fn == SHARES_FILE or fn.startswith(".hcpart-"):
                        continue
                    fp = os.path.join(root, fn)
                    arc = os.path.relpath(fp, base).replace(os.sep, "/")
                    try:
                        z.write(fp, arc)
                    except OSError:
                        pass
        name = (os.path.basename(abs_p) or "云盘文件夹") + ".zip"
        return tmp.name, name

    def backup_zip(self):
        """Export user-visible cloud files plus appearance/name config as a zip."""
        skip_names = {TRASH, VERSIONS, SHARES_FILE, BSHARES_FILE, GUESTS_FILE,
                      FAVORITES_FILE, RECENT_FILE}
        tmp = tempfile.NamedTemporaryFile(prefix="homecloud-backup-", suffix=".zip", delete=False)
        tmp.close()
        count = 0
        total = 0
        try:
            with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED, allowZip64=True,
                                 compresslevel=3) as z:
                for base, dirs, files in os.walk(self.root):
                    dirs[:] = sorted(
                        d for d in dirs
                        if d not in skip_names and not d.startswith(".hcpart-")
                        and not os.path.islink(os.path.join(base, d))
                    )
                    rel_base = os.path.relpath(base, self.root)
                    if rel_base != ".":
                        z.writestr("files/" + rel_base.replace(os.sep, "/") + "/", "")
                    for name in sorted(files):
                        if name in skip_names or name.startswith(".hcpart-"):
                            continue
                        fp = os.path.join(base, name)
                        if os.path.islink(fp) or not os.path.isfile(fp):
                            continue
                        rel = os.path.relpath(fp, self.root).replace(os.sep, "/")
                        try:
                            z.write(fp, "files/" + rel)
                            count += 1
                            total += os.path.getsize(fp)
                        except OSError:
                            pass
                manifest = {
                    "format": "homecloud-backup",
                    "version": 1,
                    "created_at": int(time.time()),
                    "app_version": VERSION,
                    "name": self.name,
                    "files": count,
                }
                z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
                cfg = {"name": self.name, "appearance": get_appearance()}
                z.writestr("config.json", json.dumps(cfg, ensure_ascii=False, indent=1))
        except Exception:
            try:
                os.remove(tmp.name)
            except OSError:
                pass
            raise
        name = "homecloud-backup-%s.zip" % time.strftime("%Y%m%d-%H%M%S")
        return tmp.name, name, count, total

    def restore_backup_zip(self, zip_path):
        """Validate a HomeCloud backup and restore its files by overwrite/merge with rollback."""
        max_files = 50000
        max_total = 4 * 1024 * 1024 * 1024
        with zipfile.ZipFile(zip_path) as z:
            try:
                manifest = json.loads(z.read("manifest.json").decode("utf-8"))
            except Exception:
                raise ValueError("不是有效的云盘备份包（缺少 manifest.json）")
            if (not isinstance(manifest, dict) or manifest.get("format") != "homecloud-backup"
                    or manifest.get("version") != 1):
                raise ValueError("备份包格式不对或版本不支持")
            files = []
            dirs = []
            total = 0
            for info in z.infolist():
                name = info.filename
                if not name or name in ("manifest.json", "config.json"):
                    continue
                if name.endswith("/"):
                    if name.startswith("files/"):
                        rel = name[6:].rstrip("/")
                        if rel:
                            if ("\\" in rel or rel.startswith("/")
                                    or any(p in ("", ".", "..") for p in rel.split("/"))):
                                raise ValueError("备份包含不安全的路径")
                            dirs.append(rel)
                    continue
                if not name.startswith("files/"):
                    raise ValueError("备份包含不支持的路径")
                rel = name[6:]
                if ("\\" in rel or rel.startswith("/") or "\x00" in rel
                        or any(p in ("", ".", "..") for p in rel.split("/"))):
                    raise ValueError("备份包含不安全的路径")
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    raise ValueError("备份不能包含符号链接")
                if info.file_size > 2 * 1024 * 1024 * 1024:
                    raise ValueError("备份里有单个文件超过 2GB")
                total += info.file_size
                if total > max_total or len(files) >= max_files:
                    raise ValueError("备份包太大或文件太多")
                files.append((info, rel))
            try:
                cfg = json.loads(z.read("config.json").decode("utf-8"))
            except KeyError:
                cfg = None
            except Exception:
                raise ValueError("备份包配置文件损坏")
            root = self._root
            root_prefix = os.path.abspath(root) + os.sep
            rollback = tempfile.mkdtemp(prefix="homecloud-rollback-",
                                        dir=os.path.dirname(root) or ".")
            created = []
            overwritten = []
            written = 0
            tmp_dest = None
            try:
                for rel in dirs:
                    dest = os.path.join(root, *rel.split("/"))
                    if not os.path.abspath(dest).startswith(root_prefix):
                        raise ValueError("备份包含不安全的路径")
                    os.makedirs(dest, exist_ok=True)
                for info, rel in files:
                    dest = os.path.join(root, *rel.split("/"))
                    if not os.path.abspath(dest).startswith(root_prefix):
                        raise ValueError("备份包含不安全的路径")
                    if os.path.isdir(dest):
                        raise ValueError("备份里的文件与现有文件夹重名：%s" % rel)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    existed = os.path.exists(dest)
                    if existed:
                        rb = os.path.join(rollback, *rel.split("/"))
                        os.makedirs(os.path.dirname(rb), exist_ok=True)
                        shutil.copy2(dest, rb)
                        overwritten.append(rel)
                    tmp_dest = dest + ".hcrestore.tmp"
                    with z.open(info) as src, open(tmp_dest, "wb") as out:
                        shutil.copyfileobj(src, out, CHUNK)
                    os.replace(tmp_dest, dest)
                    tmp_dest = None
                    if not existed:
                        created.append(rel)
                    written += 1
            except Exception:
                for rel in created:
                    try:
                        os.remove(os.path.join(root, *rel.split("/")))
                    except OSError:
                        pass
                for rel in overwritten:
                    rb = os.path.join(rollback, *rel.split("/"))
                    dest = os.path.join(root, *rel.split("/"))
                    if os.path.isfile(rb):
                        try:
                            os.makedirs(os.path.dirname(dest), exist_ok=True)
                            shutil.copy2(rb, dest)
                        except OSError:
                            pass
                raise
            finally:
                if tmp_dest:
                    try:
                        os.remove(tmp_dest)
                    except OSError:
                        pass
                shutil.rmtree(rollback, ignore_errors=True)
        applied = False
        if isinstance(cfg, dict):
            try:
                settings = load_settings()
                changed = False
                nm = str(cfg.get("name") or "").strip()
                if 1 <= len(nm) <= 24 and settings.get("name") != nm:
                    settings["name"] = nm
                    self.name = nm
                    changed = True
                app = cfg.get("appearance")
                if isinstance(app, dict):
                    color = str(app.get("color") or "").strip()
                    icon = str(app.get("icon") or "cloud").strip()
                    theme = str(app.get("theme") or "default").strip()
                    density = str(app.get("density") or "normal").strip()
                    if (re.fullmatch(r"#[0-9a-fA-F]{6}", color) and icon in APPEARANCE_ICONS
                            and theme in APPEARANCE_THEMES and density in APPEARANCE_DENSITIES):
                        settings["appearance"] = {
                            "color": color.lower(), "icon": icon,
                            "theme": theme, "density": density,
                        }
                        changed = True
                if changed:
                    save_settings(settings)
                    applied = True
            except Exception:
                applied = False
        self._usage_cache = None
        return {"files": written, "bytes": total, "config": applied}


class Handler(BaseHTTPRequestHandler):
    server_version = "HomeCloud/" + VERSION
    sys_version = ""

    # ---------- base helpers ----------
    @property
    def cloud(self):
        return self.server.cloud

    def log_message(self, fmt, *args):
        if getattr(self.server, "verbose", False):
            sys.stderr.write("[%s] %s\n" % (now_str(), fmt % args))

    def json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def ok(self, **kw):
        body = {"ok": True}
        body.update(kw)
        self.json(body)

    def fail(self, msg, code=400):
        self.json({"ok": False, "error": str(msg)}, code)

    def authorized(self):
        auth = self.cloud.auth
        if auth is not None:
            given = self.headers.get("X-HC-Local") or ""
            token = auth.local_token()
            if given and token and hmac.compare_digest(given, token):
                self.cloud.set_scope("")
                return True
        if auth is None or not auth.enabled():
            self.cloud.set_scope("")
            return True
        account = auth.account_for(self.session_token())
        if account is None:
            return False
        self.cloud.set_scope(auth.scope_root(account))
        return True

    def current_account(self):
        auth = self.cloud.auth
        if auth is None or not auth.enabled():
            return None
        return auth.account_for(self.session_token())

    def is_admin(self):
        auth = self.cloud.auth
        return bool(auth is None or auth.is_admin(self.current_account()))

    def require_admin(self):
        if not self.is_admin():
            raise PermissionError("需要管理员权限")

    def require_write(self):
        auth = self.cloud.auth
        if auth and auth.readonly(self.current_account()):
            raise PermissionError("这个账号是只读的")

    def session_token(self):
        cookie = self.headers.get("Cookie", "") or ""
        m = re.search(r"(?:^|;\s*)hc_auth=([0-9a-f]{16,})", cookie)
        return m.group(1) if m else ""

    def json_cookie(self, obj, cookie):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Set-Cookie", cookie)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def cookie_secure(self):
        proto = (self.headers.get("X-Forwarded-Proto") or "").lower()
        return "; Secure" if proto == "https" else ""

    def need_auth(self):
        self.fail("需要密码登录", 401)

    def read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("请求格式错误")
        return data if isinstance(data, dict) else {}

    def send_headers(self, code, ctype, length, extra=None, download=None, inline=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if download:
            quoted = urllib.parse.quote(download)
            fallback = re.sub(r"[^\x20-\x7e]", "_", download).replace('"', "_") or "download"
            disp = "inline" if inline else "attachment"
            self.send_header("Content-Disposition", '%s; filename="%s"; filename*=UTF-8\'\'%s'
                             % (disp, fallback, quoted))
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()

    def send_bytes(self, data, ctype="text/plain; charset=utf-8", download=None):
        self.send_headers(200, ctype, len(data), download=download)
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_fs_file(self, abs_path, download=None, inline=False):
        try:
            st = os.stat(abs_path)
        except OSError:
            return self.fail("文件不存在", 404)
        if not os.path.isfile(abs_path):
            return self.fail("不是文件", 400)
        size = st.st_size
        ctype = MIME_OVERRIDE.get(os.path.splitext(abs_path)[1].lower())
        if not ctype:
            ctype = mimetypes.guess_type(abs_path)[0] or "application/octet-stream"
        start, end = 0, size - 1
        code = 200
        extra = {}
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)$", rng.split(",")[0].strip())
            if m:
                a, b = m.group(1), m.group(2)
                if a == "" and b != "":
                    start, end = max(0, size - int(b)), size - 1
                elif a != "":
                    start = int(a)
                    if b != "":
                        end = min(int(b), size - 1)
                if start > end or start >= size:
                    return self.fail("范围不合法", 416)
                code = 206
                extra["Content-Range"] = "bytes %d-%d/%d" % (start, end, size)
        length = (end - start + 1) if size else 0
        self.send_headers(code, ctype, length, extra=extra, download=download, inline=inline)
        self._sent_ok_eof = False
        written = 0
        try:
            with open(abs_path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(CHUNK, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    written += len(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        # 只有「请求范围全部写完」且「这次请求覆盖到文件末尾」才算一次完整下载
        # 这样浏览器断点续传/分片下载也能正确计到一次
        self._sent_ok_eof = (written >= length and end >= size - 1)
        return written

    # ---------- WebDAV（把云盘映射成网络驱动器） ----------
    def _is_webdav(self):
        p = urllib.parse.urlparse(self.path).path
        return p == "/webdav" or p.startswith("/webdav/")

    def do_HEAD(self):
        if self._is_webdav():
            return self.handle_webdav()
        try:
            parsed = urllib.parse.urlparse(self.path)
            path, q = parsed.path, urllib.parse.parse_qs(parsed.query)
            if path.startswith("/s/"):
                m = re.match(r"^/s/([0-9a-f]{32})(/download)?/?$", path)
                if not m:
                    return self.fail("页面不存在", 404)
                token, is_dl = m.group(1), bool(m.group(2))
                share = self.cloud.get_share(token)
                if not share:
                    return self.send_share_error("链接已过期或被取消")
                auth = self.cloud.auth
                if auth is not None:
                    self.cloud.set_scope(auth.scope_root(share.get("owner")))
                if share.get("pass_hash") and not self.share_unlocked(share):
                    return self.fail("需要提取码", 403)
                if not is_dl:
                    return self.send_headers(200, "text/html; charset=utf-8", 0)
                if (share.get("max_downloads")
                        and int(share.get("downloads", 0)) >= int(share["max_downloads"])):
                    return self.fail("下载次数已经用完了", 403)
                base = self.cloud.share_abs(share)
                if not os.path.exists(base):
                    return self.fail("文件已被删除", 404)
                if os.path.isdir(base):
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                st = os.stat(base)
                ctype = (MIME_OVERRIDE.get(os.path.splitext(base)[1].lower())
                         or mimetypes.guess_type(base)[0] or "application/octet-stream")
                return self.send_headers(200, ctype, st.st_size, download=os.path.basename(base))
            if path == "/download":
                if not self.authorized():
                    return self.fail("需要登录", 401)
                rel = (q.get("path") or [""])[0]
                abs_p, _ = self.cloud.safe(rel)
                if not os.path.isfile(abs_p):
                    return self.fail("文件不存在", 404)
                st = os.stat(abs_p)
                ctype = (MIME_OVERRIDE.get(os.path.splitext(abs_p)[1].lower())
                         or mimetypes.guess_type(abs_p)[0] or "application/octet-stream")
                return self.send_headers(200, ctype, st.st_size, download=os.path.basename(abs_p))
            if path in ("/", "/index.html"):
                return self.send_headers(200, "text/html; charset=utf-8", 0)
            return self.fail("接口不存在", 404)
        except Exception:
            return self.fail("服务器出错", 500)

    def do_OPTIONS(self):
        if self._is_webdav():
            return self.handle_webdav()
        self.send_response(200)
        self.send_header("Allow", "GET, HEAD, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_PROPFIND(self):
        return self.handle_webdav() if self._is_webdav() else self.fail("接口不存在", 404)

    def do_PROPPATCH(self):
        return self.handle_webdav() if self._is_webdav() else self.fail("接口不存在", 404)

    def do_PUT(self):
        return self.handle_webdav() if self._is_webdav() else self.fail("接口不存在", 404)

    def do_DELETE(self):
        return self.handle_webdav() if self._is_webdav() else self.fail("接口不存在", 404)

    def do_MKCOL(self):
        return self.handle_webdav() if self._is_webdav() else self.fail("接口不存在", 404)

    def do_MOVE(self):
        return self.handle_webdav() if self._is_webdav() else self.fail("接口不存在", 404)

    def do_COPY(self):
        return self.handle_webdav() if self._is_webdav() else self.fail("接口不存在", 404)

    def do_LOCK(self):
        return self.handle_webdav() if self._is_webdav() else self.fail("接口不存在", 404)

    def do_UNLOCK(self):
        return self.handle_webdav() if self._is_webdav() else self.fail("接口不存在", 404)

    def webdav_base(self):
        parsed = urllib.parse.urlparse(self.path)
        raw = urllib.parse.unquote(parsed.path or "")
        if raw == "/webdav":
            return ""
        if raw.startswith("/webdav/"):
            return raw[len("/webdav/"):].rstrip("/")
        raise ValueError("bad webdav path")

    def webdav_auth_ok(self):
        auth = self.cloud.auth
        if auth is None or not auth.enabled():
            self._dav_account = None
            self.cloud.set_scope("")
            return True
        header = self.headers.get("Authorization", "") or ""
        if not header.startswith("Basic "):
            return False
        try:
            raw = base64.b64decode(header[6:].strip()).decode("utf-8", "ignore")
            user, _sep, pwd = raw.partition(":")
            user = urllib.parse.unquote(user.strip())
            if user in ("", "admin", "管理员", AuthManager.ADMIN):
                ok = auth.verify_owner(pwd)
                account = AuthManager.ADMIN
            else:
                ok = auth.verify_user(user, pwd)
                account = user
        except Exception:
            return False
        if not ok:
            return False
        self._dav_account = account
        self.cloud.set_scope(auth.scope_root(account))
        return True

    def webdav_reply(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("DAV", "1, 2")
        self.send_header("Server", "HomeCloud/" + VERSION)
        self.send_header("MS-Author-Via", "DAV")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body and self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def webdav_401(self):
        self.webdav_reply(401, "Unauthorized", headers={
            "WWW-Authenticate": 'Basic realm="HomeCloud", charset="UTF-8"'})

    def dav_time(self, ts):
        return time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(ts))

    def dav_href(self, abs_path):
        rel = os.path.relpath(abs_path, self.cloud.root)
        if rel == ".":
            return "/webdav/"
        parts = rel.split(os.sep)
        return "/webdav/" + "/".join(urllib.parse.quote(p) for p in parts)

    def dav_response_xml(self, abs_path):
        try:
            st = os.stat(abs_path)
        except OSError:
            return ""
        is_dir = os.path.isdir(abs_path)
        href = self.dav_href(abs_path)
        if is_dir and not href.endswith("/"):
            href += "/"
        name = os.path.basename(abs_path) or "/"
        props = ["<D:displayname>%s</D:displayname>" % html.escape(name),
                 "<D:getlastmodified>%s</D:getlastmodified>" % self.dav_time(st.st_mtime),
                 "<D:creationdate>%s</D:creationdate>"
                 % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_ctime)),
                 '<D:getetag>"%x-%x"</D:getetag>' % (int(st.st_mtime), st.st_size)]
        if is_dir:
            props.append("<D:resourcetype><D:collection/></D:resourcetype>")
            props.append("<D:getcontentlength>0</D:getcontentlength>")
        else:
            props.append("<D:resourcetype/>")
            props.append("<D:getcontentlength>%d</D:getcontentlength>" % st.st_size)
            ctype = mimetypes.guess_type(abs_path)[0] or "application/octet-stream"
            props.append("<D:getcontenttype>%s</D:getcontenttype>" % html.escape(ctype))
        return ("<D:response><D:href>%s</D:href><D:propstat><D:prop>%s</D:prop>"
                "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
                % (html.escape(href), "".join(props)))

    def dav_collect(self, abs_path, depth):
        out = [abs_path]
        if depth == "0" or not os.path.isdir(abs_path):
            return out
        if depth == "infinity":
            for root, dirs, files in os.walk(abs_path):
                dirs[:] = [d for d in dirs if d != TRASH]
                for d in dirs:
                    out.append(os.path.join(root, d))
                for f in sorted(files):
                    if f in (SHARES_FILE,) or f.startswith(".hcpart-"):
                        continue
                    out.append(os.path.join(root, f))
                if len(out) > 3000:
                    break
        else:
            try:
                names = sorted(os.listdir(abs_path))
            except OSError:
                names = []
            for name in names:
                if name in (TRASH, SHARES_FILE, BSHARES_FILE, GUESTS_FILE) or name.startswith(".hcpart-"):
                    continue
                out.append(os.path.join(abs_path, name))
        return out

    def dav_options(self):
        self.webdav_reply(200, b"", headers={
            "Allow": "OPTIONS, GET, HEAD, PUT, DELETE, PROPFIND, PROPPATCH, MKCOL, MOVE, COPY, LOCK, UNLOCK"})

    def dav_propfind(self):
        depth = (self.headers.get("Depth") or "1").strip().lower()
        try:
            abs_path, _rel = self.cloud.safe(self.webdav_base())
        except ValueError:
            return self.webdav_reply(400)
        if not os.path.exists(abs_path):
            return self.webdav_reply(404)
        responses = "".join(self.dav_response_xml(p) for p in self.dav_collect(abs_path, depth))
        body = ('<?xml version="1.0" encoding="utf-8"?>'
                '<D:multistatus xmlns:D="DAV:">%s</D:multistatus>' % responses)
        self.webdav_reply(207, body, "application/xml; charset=utf-8")

    def dav_proppatch(self):
        try:
            href = html.escape(self.dav_href(self.cloud.safe(self.webdav_base())[0]))
        except Exception:
            href = "/webdav/"
        body = ('<?xml version="1.0" encoding="utf-8"?>'
                '<D:multistatus xmlns:D="DAV:"><D:response><D:href>%s</D:href>'
                '<D:propstat><D:prop/><D:status>HTTP/1.1 200 OK</D:status></D:propstat>'
                '</D:response></D:multistatus>' % href)
        self.webdav_reply(207, body, "application/xml; charset=utf-8")

    def dav_get(self):
        try:
            abs_path, _rel = self.cloud.safe(self.webdav_base())
        except ValueError:
            return self.webdav_reply(400)
        if not os.path.exists(abs_path):
            return self.webdav_reply(404)
        if os.path.isdir(abs_path):
            return self.webdav_reply(405)
        try:
            st = os.stat(abs_path)
        except OSError:
            return self.webdav_reply(404)
        ctype = mimetypes.guess_type(abs_path)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(st.st_size))
        self.send_header("Last-Modified", self.dav_time(st.st_mtime))
        self.send_header("ETag", '"%x-%x"' % (int(st.st_mtime), st.st_size))
        self.send_header("DAV", "1, 2")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(abs_path, "rb") as f:
                while True:
                    chunk = f.read(CHUNK)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def dav_put(self):
        try:
            rel = self.webdav_base()
            if not rel:
                return self.webdav_reply(405)
            abs_target, _ = self.cloud.safe(rel)
            parent_rel = rel.rsplit("/", 1)[0] if "/" in rel else ""
            abs_parent, _ = self.cloud.safe(parent_rel)
        except ValueError:
            return self.webdav_reply(400)
        if os.path.isdir(abs_target):
            return self.webdav_reply(405)
        if not os.path.isdir(abs_parent):
            return self.webdav_reply(409)
        existed = os.path.exists(abs_target)
        tmp = os.path.join(abs_parent, ".hcpart-dav-" + uuid.uuid4().hex)
        try:
            length = self.headers.get("Content-Length")
            try:
                total = int(length) if length is not None else -1
            except ValueError:
                total = -1
            with open(tmp, "wb") as f:
                if total >= 0:
                    remaining = total
                    while remaining > 0:
                        chunk = self.rfile.read(min(CHUNK, remaining))
                        if not chunk:
                            break
                        f.write(chunk)
                        remaining -= len(chunk)
                else:
                    while True:
                        line = self.rfile.readline(65536).strip()
                        if not line:
                            break
                        try:
                            size = int(line.split(b";")[0], 16)
                        except ValueError:
                            break
                        if size == 0:
                            self.rfile.readline()
                            break
                        remaining = size
                        while remaining > 0:
                            chunk = self.rfile.read(min(CHUNK, remaining))
                            if not chunk:
                                break
                            f.write(chunk)
                            remaining -= len(chunk)
                        self.rfile.readline()
            if existed:
                try:
                    self.cloud.save_version(rel, "WebDAV 覆盖前")
                except Exception:
                    pass
            os.replace(tmp, abs_target)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return self.webdav_reply(500)
        self.cloud._usage_cache = None
        return self.webdav_reply(204 if existed else 201)

    def dav_mkcol(self):
        try:
            rel = self.webdav_base()
            if not rel:
                return self.webdav_reply(405)
            abs_path, _ = self.cloud.safe(rel)
        except ValueError:
            return self.webdav_reply(400)
        if os.path.exists(abs_path):
            return self.webdav_reply(405)
        if not os.path.isdir(os.path.dirname(abs_path)):
            return self.webdav_reply(409)
        try:
            os.makedirs(abs_path)
        except OSError:
            return self.webdav_reply(500)
        self.cloud._usage_cache = None
        return self.webdav_reply(201)

    def dav_delete(self):
        try:
            rel = self.webdav_base()
            if not rel:
                return self.webdav_reply(403)
            abs_path, _ = self.cloud.safe(rel)
        except ValueError:
            return self.webdav_reply(400)
        if not os.path.exists(abs_path):
            return self.webdav_reply(404)
        try:
            if os.path.isdir(abs_path):
                shutil.rmtree(abs_path)
            else:
                os.remove(abs_path)
        except OSError:
            return self.webdav_reply(500)
        self.cloud._usage_cache = None
        return self.webdav_reply(204)

    def dav_move(self, copy=False):
        try:
            src_rel = self.webdav_base()
            if not src_rel:
                return self.webdav_reply(403)
            src, _ = self.cloud.safe(src_rel)
            dest_header = self.headers.get("Destination", "") or ""
            dpath = urllib.parse.unquote(urllib.parse.urlparse(dest_header).path or "")
            if dpath == "/webdav" or dpath == "/webdav/":
                return self.webdav_reply(403)
            if not dpath.startswith("/webdav/"):
                return self.webdav_reply(502)
            dst, _ = self.cloud.safe(dpath[len("/webdav/"):])
        except ValueError:
            return self.webdav_reply(400)
        if not os.path.exists(src):
            return self.webdav_reply(404)
        existed = os.path.exists(dst)
        if existed:
            if (self.headers.get("Overwrite") or "T").upper() == "F":
                return self.webdav_reply(412)
            try:
                if os.path.isdir(dst):
                    shutil.rmtree(dst)
                else:
                    os.remove(dst)
            except OSError:
                return self.webdav_reply(500)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            if copy:
                if os.path.isdir(src):
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)
            else:
                shutil.move(src, dst)
        except OSError:
            return self.webdav_reply(500)
        self.cloud._usage_cache = None
        return self.webdav_reply(204 if existed else 201)

    def dav_lock(self):
        token = "opaquelocktoken:" + uuid.uuid4().hex
        body = ('<?xml version="1.0" encoding="utf-8"?>'
                '<D:prop xmlns:D="DAV:"><D:lockdiscovery><D:activelock>'
                '<D:locktype><D:write/></D:locktype>'
                '<D:lockscope><D:exclusive/></D:lockscope>'
                '<D:depth>infinity</D:depth><D:timeout>Second-600</D:timeout>'
                '<D:locktoken><D:href>%s</D:href></D:locktoken>'
                '</D:activelock></D:lockdiscovery></D:prop>' % token)
        self.webdav_reply(200, body, "application/xml; charset=utf-8",
                          headers={"Lock-Token": "<%s>" % token})

    def dav_unlock(self):
        self.webdav_reply(204)

    def handle_webdav(self):
        if not self.webdav_auth_ok():
            security_log("webdav_auth_fail", ip=self.client_address[0],
                         path=self.path, ua=self.headers.get("User-Agent") or "")
            return self.webdav_401()
        if self.command in ("PUT", "DELETE", "MKCOL", "MOVE", "COPY", "PROPPATCH", "LOCK", "UNLOCK"):
            auth = self.cloud.auth
            if auth and auth.readonly(getattr(self, "_dav_account", None)):
                return self.webdav_reply(403)
        try:
            cmd = self.command
            if cmd == "OPTIONS":
                return self.dav_options()
            if cmd in ("GET", "HEAD"):
                return self.dav_get()
            if cmd == "PUT":
                return self.dav_put()
            if cmd == "DELETE":
                return self.dav_delete()
            if cmd == "MKCOL":
                return self.dav_mkcol()
            if cmd == "PROPFIND":
                return self.dav_propfind()
            if cmd == "PROPPATCH":
                return self.dav_proppatch()
            if cmd == "MOVE":
                return self.dav_move(copy=False)
            if cmd == "COPY":
                return self.dav_move(copy=True)
            if cmd == "LOCK":
                return self.dav_lock()
            if cmd == "UNLOCK":
                return self.dav_unlock()
            return self.webdav_reply(405)
        except ValueError:
            return self.webdav_reply(400)
        except Exception as e:
            sys.stderr.write("[%s] webdav %s 出错: %r\n" % (now_str(), self.command, e))
            return self.webdav_reply(500)

    # ---------- routes ----------
    def do_GET(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            q = urllib.parse.parse_qs(parsed.query)
            if path in ("/", "/index.html"):
                idx = os.path.join(STATIC_DIR, "index.html")
                if not os.path.exists(idx):
                    return self.fail("缺少 static/index.html", 500)
                with open(idx, "rb") as f:
                    html = f.read().replace(b"__V__", VERSION.encode("utf-8"))
                return self.send_bytes(html, "text/html; charset=utf-8")
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if path == "/manifest.webmanifest":
                return self.serve_static("manifest.webmanifest")
            if path == "/sw.js":
                return self.serve_static("sw.js")
            if path.startswith("/static/"):
                return self.serve_static(path[len("/static/"):])

            # 分享页：公开访问，不需要登录（链接本身就是凭证）
            if path.startswith("/s/"):
                return self.handle_share(path, q)
            if path.startswith("/b/"):
                return self.handle_backup_share(path, q)
            if path.startswith("/u/"):
                return self.handle_guest(path, q)

            # WebDAV：独立的 Basic 鉴权
            if self._is_webdav():
                return self.handle_webdav()

            # 登录状态先于鉴权判断，未登录时前端靠它显示登录框
            if path == "/api/ping":
                return self.json({"ok": True, "name": self.cloud.name, "version": VERSION,
                                  "auth_required": bool(self.cloud.auth and self.cloud.auth.enabled())})
            if path == "/api/security/log":
                self.require_admin()
                try:
                    limit = int((q.get("limit") or ["80"])[0])
                except ValueError:
                    limit = 80
                limit = max(1, min(200, limit))
                with _sec_lock:
                    items = list(_sec_recent)[-limit:]
                out = []
                for it in reversed(items):
                    out.append({"at": it.get("at"), "kind": it.get("kind"),
                                "ip": self.cloud.mask_ip(it.get("ip")),
                                "path": it.get("path"), "ua": it.get("ua"),
                                "detail": it.get("detail")})
                return self.json({"ok": True, "events": out})
            if path == "/api/appearance":
                return self.json({"ok": True, "appearance": get_appearance()})
            if path == "/app-icon.svg":
                app = get_appearance()
                data = app_icon_svg(app["color"], app["icon"]).encode("utf-8")
                self.send_headers(200, "image/svg+xml", len(data))
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            if path.startswith("/avatar/"):
                account = urllib.parse.unquote(path[len("/avatar/"):]).strip("/") or AuthManager.ADMIN
                if account in ("admin", "管理员", ""):
                    account = AuthManager.ADMIN
                fp = avatar_file(account)
                if not fp:
                    return self.fail("没有头像", 404)
                ctype = {".png": "image/png", ".jpg": "image/jpeg",
                         ".webp": "image/webp", ".gif": "image/gif"}.get(
                    os.path.splitext(fp)[1], "application/octet-stream")
                try:
                    with open(fp, "rb") as f:
                        data = f.read()
                except OSError:
                    return self.fail("头像读取失败", 500)
                self.send_headers(200, ctype, len(data))
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return


            if not self.authorized():
                security_log("unauthorized", ip=self.client_address[0], path=path,
                             ua=self.headers.get("User-Agent") or "")
                return self.need_auth()

            if path == "/api/favorites":
                return self.json({"ok": True, "items": self.cloud.favorites_list()})
            if path == "/api/recent":
                return self.json({"ok": True, "items": self.cloud.recent_list()})
            if path == "/api/versions":
                rel = (q.get("path") or [""])[0]
                return self.json({"ok": True, "versions": self.cloud.list_versions(rel)})
            if path == "/api/version/download":
                rel = (q.get("path") or [""])[0]
                vid = (q.get("id") or [""])[0]
                vp = self.cloud.version_file(rel, vid)
                return self.send_fs_file(vp, download=os.path.basename(rel) + "." + vid)
            if path == "/api/text":
                rel = (q.get("path") or [""])[0]
                return self.json({"ok": True, "text": self.cloud.read_text(rel)})
            if path == "/api/duplicates":
                return self.json({"ok": True, "result": self.cloud.find_duplicates()})
            if path == "/api/tasks":
                tasks = getattr(self.server, "tasks", None)
                data = tasks.status() if tasks else {"offline": [], "extract": []}
                auth = self.cloud.auth
                account = self.current_account()
                if auth and auth.enabled() and not auth.is_admin(account):
                    for key in ("offline", "extract"):
                        data[key] = [t for t in data[key] if t.get("owner") == account]
                return self.json({"ok": True, "tasks": data})
            if path == "/api/me":
                auth = self.cloud.auth
                account = self.current_account() if auth and auth.enabled() else None
                is_admin_user = bool(auth is None or auth.is_admin(account))
                who = "admin" if is_admin_user else (account or "")
                avatar_account = AuthManager.ADMIN if is_admin_user else (account or AuthManager.ADMIN)
                return self.json({"ok": True, "me": {
                    "admin": is_admin_user,
                    "username": who,
                    "avatar": avatar_url(avatar_account),
                    "has_avatar": bool(avatar_file(avatar_account)),
                    "multi_user": bool(auth and auth.multi_user()),
                    "auth": bool(auth and auth.enabled()),
                    "readonly": bool(auth and auth.readonly(account)),
                }})
            if path == "/api/users":
                self.require_admin()
                auth = self.cloud.auth
                return self.json({"ok": True,
                                  "users": auth.list_users() if auth else [],
                                  "multi_user": bool(auth and auth.multi_user()),
                                  "admin_password": bool(auth and auth.enabled_owner())})
            if path == "/api/photo":
                self.require_admin()
                return self.json({"ok": True, "photo": photo_backup_status()})
            if path == "/api/backup":
                self.require_admin()
                return self.json({"ok": True, "backup": backup_status()})
            if path == "/api/backup/guests":
                self.require_admin()
                return self.json({"ok": True, "guests": self.cloud.list_guests()})
            if path == "/api/backup/shares":
                self.require_admin()
                return self.json({"ok": True, "shares": self.cloud.list_backup_shares()})
            if path == "/api/backup/browse":
                self.require_admin()
                sid = (q.get("id") or [""])[0]
                prefix = (q.get("path") or [""])[0]
                if not sid:
                    raise ValueError("缺少快照 id")
                if backup_engine is None:
                    raise ValueError("备份引擎缺失")
                settings, cfg = backup_settings()
                data = backup_engine.browse_snapshot(settings.get("root") or "",
                                                     cfg.get("device") or "我的手机", sid, prefix)
                return self.json({"ok": True, "browse": data})
            if path == "/api/backup/file":
                self.require_admin()
                sid = (q.get("id") or [""])[0]
                rel = (q.get("rel") or [""])[0]
                if not sid or not rel:
                    raise ValueError("参数不完整")
                if backup_engine is None:
                    raise ValueError("备份引擎缺失")
                settings, cfg = backup_settings()
                abs_p = backup_engine.resolve_entry(settings.get("root") or "",
                                                    cfg.get("device") or "我的手机", sid, rel)
                if not abs_p or not os.path.isfile(abs_p):
                    return self.fail("文件不存在", 404)
                return self.send_fs_file(abs_p, download=os.path.basename(rel))
            if path == "/api/backup/snapshot":
                self.require_admin()
                sid = (q.get("id") or [""])[0]
                if not sid:
                    raise ValueError("缺少快照 id")
                settings, cfg = backup_settings()
                if backup_engine is None:
                    raise ValueError("备份引擎缺失")
                manifest = backup_engine.load_manifest(settings.get("root") or "",
                                                       cfg.get("device") or "我的手机", sid)
                return self.json({"ok": True, "manifest": manifest})
            if path == "/api/server/monitor":
                self.require_admin()
                return self.json({"ok": True, "monitor": syspanel.monitor_snapshot()})
            if path == "/api/server/cron":
                self.require_admin()
                return self.json({"ok": True, "tasks": syspanel.list_cron()})
            if path == "/api/server/logs":
                self.require_admin()
                return self.json({"ok": True, "logs": syspanel.list_logs()})
            if path == "/api/server/log":
                self.require_admin()
                name = (q.get("file") or [""])[0]
                tail = (q.get("tail") or ["200"])[0]
                return self.json({"ok": True, "log": syspanel.read_log(name, tail)})
            if path == "/api/server/services":
                self.require_admin()
                return self.json({"ok": True, "services": self.server_service_status()})
            if path == "/api/server/components":
                self.require_admin()
                return self.json({"ok": True, "components": syspanel.list_components()})
            if path == "/api/server/ports":
                self.require_admin()
                extra = (q.get("port") or [""])[0]
                port = int(getattr(getattr(self.server, "tunnel", None), "port", 8899) or 8899)
                return self.json({"ok": True, "ports": syspanel.list_ports(port, extra)})
            if path == "/api/system":
                self.require_admin()
                return self.json({"ok": True, "system": system_status(self.server)})

            if path == "/api/shares":
                return self.json({"ok": True, "shares": self.cloud.list_shares(),
                                  "usage": self.cloud.usage()})
            if path == "/api/share/stats":
                token = (q.get("token") or [""])[0]
                share = self.cloud.get_share(token)
                if not share:
                    raise ValueError("分享不存在或已过期")
                return self.json({"ok": True, "stats": self.cloud.share_stats(share),
                                  "token": token})
            if path == "/api/share/stats/export":
                token = (q.get("token") or [""])[0]
                share = self.cloud.get_share(token)
                if not share:
                    raise ValueError("分享不存在或已过期")
                stats = self.cloud.share_stats(share)
                lines = ["日期,访问,下载"]
                for item in stats["daily"]:
                    lines.append("%s,%d,%d" % (item["date"], item["views"], item["downloads"]))
                lines.append("")
                lines.append("总计,%d,%d" % (stats["views"], stats["downloads"]))
                body = ("\ufeff" + "\n".join(lines) + "\n").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition",
                                 "attachment; filename=\"share-%s.csv\"" % token[:8])
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return

            if path == "/api/cloud/backup/export":
                self.require_admin()
                tmp_name, download_name, count, total = self.cloud.backup_zip()
                try:
                    return self.send_fs_file(tmp_name, download=download_name)
                finally:
                    try:
                        os.remove(tmp_name)
                    except OSError:
                        pass
            if path == "/api/list":
                rel, entries = self.cloud.list_dir(q.get("path", [""])[0])
                return self.json({"ok": True, "path": rel, "entries": entries,
                                  "usage": self.cloud.usage()})
            if path == "/api/search":
                return self.json({"ok": True, "entries": self.cloud.search(q.get("q", [""])[0])})
            if path == "/api/dirsize":
                rel = (q.get("path") or [""])[0]
                info = self.cloud.dir_size(rel)
                if info is None:
                    raise ValueError("文件夹不存在")
                return self.json({"ok": True, "size": info["size"], "files": info["files"]})
            if path == "/api/usage":
                return self.json({"ok": True, "usage": self.cloud.usage()})
            if path == "/api/trash":
                return self.json({"ok": True, "items": self.cloud.trash_items(),
                                  "usage": self.cloud.usage()})
            if path == "/api/type":
                kind = q.get("kind", [""])[0]
                if kind not in ("image", "video", "doc", "audio"):
                    return self.fail("分类不支持", 400)
                return self.json({"ok": True, "entries": self.cloud.collect(kind),
                                  "usage": self.cloud.usage()})
            if path == "/api/thumb":
                rel = (q.get("path") or [""])[0]
                abs_p, rel_norm = self.cloud.safe(rel)
                if not os.path.isfile(abs_p):
                    return self.fail("文件不存在", 404)
                try:
                    width = int((q.get("w") or ["160"])[0])
                except (TypeError, ValueError):
                    width = 160
                got = self.cloud.thumbnail(rel, width)
                if not got:
                    return self.send_fs_file(abs_p, download=None, inline=True)
                data, ctype = got
                self.send_headers(200, ctype, len(data), extra={"Cache-Control": "private, max-age=86400"})
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            if path == "/download" or path == "/file":
                abs_p, rel_norm = self.cloud.safe(q.get("path", [""])[0])
                inline = path == "/file" or q.get("inline", ["0"])[0] == "1"
                return self.send_fs_file(abs_p, download=os.path.basename(abs_p), inline=inline)
            if path == "/zip":
                rel = q.get("path", [""])[0]
                abs_p, rel_norm = self.cloud.safe(rel)
                if os.path.isfile(abs_p):
                    return self.send_fs_file(abs_p, download=os.path.basename(abs_p))
                got = self.cloud.zip_dir(rel)
                if not got:
                    return self.fail("文件夹不存在", 404)
                tmp_name, zname = got
                try:
                    return self.send_fs_file(tmp_name, download=zname)
                finally:
                    try:
                        os.remove(tmp_name)
                    except OSError:
                        pass
            return self.fail("接口不存在", 404)
        except PermissionError as e:
            return self.fail(str(e), 403)
        except ValueError as e:
            return self.fail(str(e), 400)
        except Exception as e:
            sys.stderr.write("[%s] GET %s 出错: %r\n" % (now_str(), self.path, e))
            return self.fail("服务器出错：%s" % e, 500)

    def serve_static(self, rel):
        rel = urllib.parse.unquote(rel)
        if ".." in rel.replace("\\", "/").split("/") or rel.startswith("/"):
            return self.fail("路径不合法", 400)
        abs_p = os.path.abspath(os.path.join(STATIC_DIR, rel))
        if not (abs_p == STATIC_DIR or abs_p.startswith(STATIC_DIR + os.sep)):
            return self.fail("路径不合法", 400)
        if not os.path.isfile(abs_p):
            return self.fail("文件不存在", 404)
        ctype = MIME_OVERRIDE.get(os.path.splitext(abs_p)[1].lower()) or "application/octet-stream"
        with open(abs_p, "rb") as f:
            data = f.read()
        self.send_headers(200, ctype, len(data),
                          extra={"Cache-Control": "no-cache"})
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------- 分享页面（公开，无需登录） ----------
    # ---------- 访客备份（别人把文件备份到我这） ----------
    def _guest_cookie_name(self, guest):
        return "guest_" + guest["token"]

    def _guest_unlocked(self, guest):
        if not guest.get("pass_hash"):
            return True
        cookie = self.headers.get("Cookie", "") or ""
        want = hashlib.sha256(("guest|" + guest["token"] + "|" + guest["pass_hash"]).encode()).hexdigest()
        m = re.search(r"(?:^|;\s*)" + re.escape(self._guest_cookie_name(guest)) + r"=([0-9a-f]+)", cookie)
        return bool(m and m.group(1) == want)

    def guest_sessions(self, token):
        base = os.path.join(getattr(self.cloud, "_root", ""), GUEST_DIR, token)
        out = []
        if os.path.isdir(base):
            for sid in sorted(os.listdir(base), reverse=True):
                if not re.match(r"^\d{8}_\d{6}$", sid):
                    continue
                mp = os.path.join(base, sid, "manifest.json")
                files = []
                started = 0
                try:
                    with open(mp, "r", encoding="utf-8") as f:
                        m = json.load(f)
                    files = m.get("files") or []
                    started = int(m.get("started_at") or 0)
                except Exception:
                    pass
                fixed = []
                for f in files:
                    fn = f.get("name") or ""
                    fixed.append({"name": fn, "size": int(f.get("size") or 0),
                                  "rel": sid + "/" + fn,
                                  "image": bool(re.search(r"\.(jpg|jpeg|png|gif|webp|bmp|heic)$", fn, re.I))})
                files = fixed
                out.append({"session": sid, "started_at": started, "files": files,
                            "bytes": sum(int(x.get("size") or 0) for x in files)})
        return out

    def handle_guest(self, path, q):
        m = re.match(r"^/u/([0-9a-f]{32})(/backup|/list|/file)?/?$", path)
        if not m:
            return self._send_html_page(share_error_html("页面不存在"), 404)
        token, sub = m.group(1), m.group(2) or ""
        guest = self.cloud.get_guest(token)
        if not guest:
            return self._send_html_page(share_error_html("邀请链接已过期或被取消"), 404)
        if not self._guest_unlocked(guest):
            return self._send_html_page(guest_landing_html(guest, False))
        if sub == "/list":
            return self.json({"ok": True, "sessions": self.guest_sessions(token)})
        if sub == "/file":
            rel = (q.get("rel") or [""])[0]
            parts = [p for p in rel.replace("\\", "/").split("/") if p]
            if len(parts) != 2 or not re.match(r"^\d{8}_\d{6}$", parts[0]):
                return self.fail("文件不存在", 404)
            name = safe_name(os.path.basename(parts[1]))
            base = os.path.join(getattr(self.cloud, "_root", ""), GUEST_DIR, token)
            abs_p = os.path.abspath(os.path.join(base, parts[0], "files", name))
            if not abs_p.startswith(os.path.abspath(base) + os.sep) or not os.path.isfile(abs_p):
                return self.fail("文件不存在", 404)
            ctype = mimetypes.guess_type(abs_p)[0] or "application/octet-stream"
            inline = ctype.startswith(("image/", "video/", "audio/", "text/"))
            return self.send_fs_file(abs_p, download=None if inline else name, inline=inline)
        if sub == "/backup":
            return self._send_html_page(guest_backup_html(guest))
        return self._send_html_page(guest_landing_html(guest, True))

    def handle_guest_upload(self, token, guest):
        name = urllib.parse.unquote(self.headers.get("X-File-Name") or "")
        name = safe_name(os.path.basename(name.replace("\\", "/")))
        sid = (self.headers.get("X-Session") or "").strip()
        if not re.match(r"^\d{8}_\d{6}$", sid):
            sid = time.strftime("%Y%m%d_%H%M%S")
        if not name:
            raise ValueError("缺少文件名")
        try:
            total = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            total = 0
        if total <= 0:
            raise ValueError("空文件，未上传")
        sdir = os.path.join(getattr(self.cloud, "_root", ""), GUEST_DIR, token, sid, "files")
        os.makedirs(sdir, exist_ok=True)
        dest = os.path.join(sdir, name)
        base, ext = os.path.splitext(dest)
        n = 1
        while os.path.exists(dest):
            dest = "%s(%d)%s" % (base, n, ext)
            n += 1
        tmp = dest + ".part"
        got = 0
        try:
            with open(tmp, "wb") as f:
                while got < total:
                    chunk = self.rfile.read(min(CHUNK, total - got))
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
            if got != total:
                raise ValueError("上传中断，请重试")
            os.replace(tmp, dest)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        with _guest_lock:
            mdir = os.path.join(getattr(self.cloud, "_root", ""), GUEST_DIR, token, sid)
            mp = os.path.join(mdir, "manifest.json")
            try:
                with open(mp, "r", encoding="utf-8") as f:
                    manifest = json.load(f)
            except Exception:
                manifest = {"session": sid, "started_at": int(time.time()), "files": []}
            manifest["files"].append({"name": os.path.basename(dest), "size": got})
            with open(mp + ".tmp", "w", encoding="utf-8") as f:
                json.dump(manifest, f, ensure_ascii=False, indent=1)
            os.replace(mp + ".tmp", mp)
        self.cloud.bump_guest(token, 1, got)
        return self.ok(name=os.path.basename(dest), size=got, session=sid)

    # ---------- 备份分享页（公开，只读） ----------
    def _bshare_cookie_name(self, share):
        return "bshare_" + share["token"]

    def _bshare_unlocked(self, share):
        if not share.get("pass_hash"):
            return True
        cookie = self.headers.get("Cookie", "") or ""
        want = hashlib.sha256(("bshare|" + share["token"] + "|" + share["pass_hash"]).encode()).hexdigest()
        m = re.search(r"(?:^|;\s*)" + re.escape(self._bshare_cookie_name(share)) + r"=([0-9a-f]+)", cookie)
        return bool(m and m.group(1) == want)

    def _send_html_page(self, text, code=200):
        data = text.encode("utf-8")
        self.send_headers(code, "text/html; charset=utf-8", len(data))
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _bshare_manifest_info(self, share):
        root = getattr(self.cloud, "_root", "")
        try:
            manifest = backup_engine.load_manifest(root, share.get("device") or "", share.get("snapshot") or "")
        except Exception:
            return None, 0
        total = sum(int(f.get("size") or 0) for f in (manifest.get("files") or [])) \
            + sum(int(f.get("size") or 0) for f in (manifest.get("data") or []))
        return manifest, total

    def handle_backup_share(self, path, q):
        m = re.match(r"^/b/([0-9a-f]{32})(/browse|/file)?/?$", path)
        if not m:
            return self._send_html_page(share_error_html("页面不存在"), 404)
        token, sub = m.group(1), m.group(2) or ""
        share = self.cloud.get_backup_share(token)
        if not share:
            return self._send_html_page(share_error_html("链接已过期或被取消"), 404)
        if not self._bshare_unlocked(share):
            return self._send_html_page(backup_share_landing_html(
                share, share.get("device") or "", share.get("snapshot") or "", {}, 0, False))
        if sub == "":
            manifest, total = self._bshare_manifest_info(share)
            if manifest is None:
                return self._send_html_page(share_error_html("备份不存在或已被删除"), 404)
            self.cloud.bump_backup_share(token, "views")
            return self._send_html_page(backup_share_landing_html(
                share, share.get("device") or "", share.get("snapshot") or "",
                manifest.get("stats") or {}, total, True))
        if sub == "/browse":
            prefix = (q.get("path") or [""])[0]
            try:
                data = backup_engine.browse_snapshot(
                    getattr(self.cloud, "_root", ""), share.get("device") or "",
                    share.get("snapshot") or "", prefix)
            except Exception:
                return self._send_html_page(share_error_html("备份不存在或已被删除"), 404)
            return self._send_html_page(backup_share_browse_html(share, data, data))
        rel = (q.get("rel") or [""])[0]
        if not rel:
            return self._send_html_page(share_error_html("缺少文件参数"), 400)
        if (share.get("max_downloads")
                and int(share.get("downloads") or 0) >= int(share["max_downloads"])):
            return self._send_html_page(share_error_html("下载次数已经用完了"), 403)
        try:
            abs_p = backup_engine.resolve_entry(getattr(self.cloud, "_root", ""),
                                                share.get("device") or "",
                                                share.get("snapshot") or "", rel)
        except Exception:
            abs_p = ""
        if not abs_p or not os.path.isfile(abs_p):
            return self._send_html_page(share_error_html("文件不存在"), 404)
        self.send_fs_file(abs_p, download=os.path.basename(rel))
        if getattr(self, "_sent_ok_eof", False):
            self.cloud.bump_backup_share(token, "downloads")

    def handle_share(self, path, q):
        m = re.match(r"^/s/([0-9a-f]{32})(/download)?/?$", path)
        if not m:
            return self.fail("页面不存在", 404)
        token, is_dl = m.group(1), bool(m.group(2))
        share = self.cloud.get_share(token)
        if not share:
            return self.send_share_error("链接已过期或被取消")
        auth = self.cloud.auth
        if auth is not None:
            self.cloud.set_scope(auth.scope_root(share.get("owner")))
        if share.get("pass_hash") and not self.share_unlocked(share):
            if is_dl:
                return self.send_share_error("需要提取码")
            return self.send_share_password_page(share)
        if is_dl:
            return self.handle_share_download(share, q)
        self.cloud.record_share_access(token, "view", self.client_address[0],
                                       self.headers.get("User-Agent") or "")
        share = self.cloud.get_share(token) or share
        return self.send_share_page(share)

    def send_share_error(self, msg, code=200):
        data = share_error_html(msg).encode("utf-8")
        self.send_headers(code, "text/html; charset=utf-8", len(data))
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_share_page(self, share):
        files = (self.cloud.share_files(share) if share.get("is_dir")
                 else [("", share.get("name") or "", share.get("size") or 0)])
        data = share_page_html(share, files, share["token"]).encode("utf-8")
        self.send_headers(200, "text/html; charset=utf-8", len(data))
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def share_cookie_name(self, share):
        return "share_" + share["token"]

    def share_unlocked(self, share):
        if not share.get("pass_hash"):
            return True
        cookie = self.headers.get("Cookie", "") or ""
        want = hashlib.sha256(("share|" + share["token"] + "|" + share["pass_hash"]).encode()).hexdigest()
        m = re.search(r"(?:^|;\s*)" + re.escape(self.share_cookie_name(share)) + r"=([0-9a-f]+)", cookie)
        return bool(m and m.group(1) == want)

    def send_share_password_page(self, share):
        data = share_password_html(share, self.share_cookie_name(share)).encode("utf-8")
        self.send_headers(200, "text/html; charset=utf-8", len(data))
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def handle_share_unlock(self, share, token):
        data = self.read_json()
        pwd = str(data.get("password") or "")
        salt = share.get("pass_salt") or ""
        try:
            ok = hmac.compare_digest(_hash_password(pwd, salt), share.get("pass_hash") or "")
        except Exception:
            ok = False
        if not ok:
            security_log("share_pw_fail", ip=self.client_address[0], path=self.path,
                         ua=self.headers.get("User-Agent") or "")
            return self.fail("提取码不对", 403)
        value = hashlib.sha256(("share|" + token + "|" + share["pass_hash"]).encode()).hexdigest()
        self.json_cookie({"ok": True},
                         "%s=%s; Path=/; Max-Age=86400; HttpOnly; SameSite=Lax"
                         % (self.share_cookie_name(share), value) + self.cookie_secure())

    def _count_share_download(self, share):
        token = share["token"]
        ip = self.client_address[0]
        if share_hit_recent(token, ip):
            return
        share_hit_mark(token, ip)
        self.cloud.bump_share_download(token, ip, self.headers.get("User-Agent") or "")

    def handle_share_download(self, share, q):
        base = self.cloud.share_abs(share)
        if not os.path.exists(base):
            return self.send_share_error("文件已被删除", 404)
        token = share["token"]
        if (share.get("max_downloads")
                and int(share.get("downloads", 0)) >= int(share["max_downloads"])):
            return self.send_share_error("下载次数已经用完了", 403)
        if q.get("zip", ["0"])[0] == "1" and share.get("is_dir"):
            got = self.cloud.zip_dir(share.get("path") or "")
            if not got:
                return self.send_share_error("文件夹不存在", 404)
            tmp_name, zname = got
            try:
                result = self.send_fs_file(tmp_name, download=zname)
                if getattr(self, "_sent_ok_eof", False):
                    self._count_share_download(share)
                return result
            finally:
                try:
                    os.remove(tmp_name)
                except OSError:
                    pass
        if share.get("is_dir"):
            rel = urllib.parse.unquote(q.get("rel", [""])[0]).replace("\\", "/")
            parts = [p for p in rel.split("/") if p not in ("", ".")]
            if any(p == ".." for p in parts):
                return self.fail("路径不合法", 400)
            target = os.path.abspath(os.path.join(base, *parts))
            if target != base and not target.startswith(base + os.sep):
                return self.fail("路径不合法", 400)
            if not os.path.isfile(target):
                return self.fail("文件不存在", 404)
            result = self.send_fs_file(target, download=os.path.basename(target))
            if getattr(self, "_sent_ok_eof", False):
                self._count_share_download(share)
            return result
        result = self.send_fs_file(base, download=os.path.basename(base))
        if getattr(self, "_sent_ok_eof", False):
            self._count_share_download(share)
        return result

    def do_POST(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            q = urllib.parse.parse_qs(parsed.query)

            m = re.match(r"^/u/([0-9a-f]{32})/unlock/?$", path)
            if m:
                token = m.group(1)
                guest = self.cloud.get_guest(token)
                if not guest:
                    return self.fail("邀请链接已过期或被取消", 404)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                form = urllib.parse.parse_qs(raw.decode("utf-8", "ignore"))
                pwd = (form.get("password") or [""])[0]
                try:
                    ok = hmac.compare_digest(_hash_password(pwd, guest.get("pass_salt") or ""),
                                             guest.get("pass_hash") or "")
                except Exception:
                    ok = False
                if not ok:
                    security_log("share_pw_fail", ip=self.client_address[0], path=self.path,
                                 ua=self.headers.get("User-Agent") or "")
                    return self.fail("提取码不对", 403)
                value = hashlib.sha256(("guest|" + token + "|" + guest["pass_hash"]).encode()).hexdigest()
                self.send_response(302)
                self.send_header("Location", "/u/" + token)
                self.send_header("Set-Cookie",
                                 "%s=%s; Path=/; Max-Age=86400; HttpOnly; SameSite=Lax"
                                 % (self._guest_cookie_name(guest), value) + self.cookie_secure())
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            m = re.match(r"^/u/([0-9a-f]{32})/upload/?$", path)
            if m:
                token = m.group(1)
                guest = self.cloud.get_guest(token)
                if not guest:
                    return self.fail("邀请链接已过期或被取消", 404)
                if not self._guest_unlocked(guest):
                    return self.fail("需要提取码", 403)
                return self.handle_guest_upload(token, guest)
            m = re.match(r"^/b/([0-9a-f]{32})/unlock/?$", path)
            if m:
                token = m.group(1)
                share = self.cloud.get_backup_share(token)
                if not share:
                    return self.fail("链接已过期或被取消", 404)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    form = urllib.parse.parse_qs(raw.decode("utf-8", "ignore"))
                except Exception:
                    form = {}
                pwd = (form.get("password") or [""])[0]
                salt = share.get("pass_salt") or ""
                try:
                    ok = hmac.compare_digest(_hash_password(pwd, salt), share.get("pass_hash") or "")
                except Exception:
                    ok = False
                if not ok:
                    security_log("share_pw_fail", ip=self.client_address[0], path=self.path,
                                 ua=self.headers.get("User-Agent") or "")
                    return self.fail("提取码不对", 403)
                value = hashlib.sha256(("bshare|" + token + "|" + share["pass_hash"]).encode()).hexdigest()
                self.send_response(302)
                self.send_header("Location", "/b/" + token)
                self.send_header("Set-Cookie",
                                 "%s=%s; Path=/; Max-Age=86400; HttpOnly; SameSite=Lax"
                                 % (self._bshare_cookie_name(share), value) + self.cookie_secure())
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            m = re.match(r"^/s/([0-9a-f]{32})/unlock/?$", path)
            if m:
                token = m.group(1)
                share = self.cloud.get_share(token)
                if not share:
                    return self.fail("链接已过期或被取消", 404)
                return self.handle_share_unlock(share, token)
            if path == "/api/login":
                data = self.read_json()
                uname = str(data.get("username") or "")
                pwd = str(data.get("password") or "")
                auth = self.cloud.auth
                if auth is None or not auth.enabled():
                    return self.ok(no_password=True)
                ip = self.client_address[0]
                ua = self.headers.get("User-Agent") or ""
                left = login_block_left(ip)
                if left > 0:
                    security_log("login_blocked", ip=ip, path="/api/login", ua=ua,
                                 detail="%ds left" % left)
                    return self.fail("尝试次数太多，请 %d 秒后再试" % left, 429)
                token = auth.login(uname, pwd)
                if token:
                    login_clear(ip)
                    security_log("login_ok", ip=ip, path="/api/login", ua=ua, detail=uname)
                    account = auth.account_for(token)
                    return self.json_cookie(
                        {"ok": True, "admin": bool(auth.is_admin(account))},
                        "hc_auth=%s; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax" % token + self.cookie_secure())
                login_record_fail(ip)
                security_log("login_fail", ip=ip, path="/api/login", ua=ua, detail=uname)
                return self.fail("用户名或密码不对", 403)
            if path == "/api/logout":
                token = self.session_token()
                if token and self.cloud.auth:
                    self.cloud.auth.revoke(token)
                return self.json_cookie({"ok": True}, "hc_auth=; Path=/; Max-Age=0")
            if path == "/api/auth/password":
                self.require_admin()
                data = self.read_json()
                action = str(data.get("action") or "set")
                auth = self.cloud.auth
                if auth is None:
                    raise ValueError("鉴权模块不可用")
                if action == "remove":
                    auth.set_password("")
                    return self.json_cookie({"ok": True, "auth": {"enabled": False}},
                                            "hc_auth=; Path=/; Max-Age=0")
                if action != "set":
                    raise ValueError("action 不合法")
                pwd = str(data.get("password") or "")
                if len(pwd) < 4:
                    raise ValueError("密码至少 4 位")
                auth.set_password(pwd)
                token = auth.issue_admin_session()
                return self.json_cookie(
                    {"ok": True, "auth": {"enabled": True}},
                    "hc_auth=%s; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax" % token + self.cookie_secure())

            if not self.authorized():
                security_log("unauthorized", ip=self.client_address[0], path=path,
                             ua=self.headers.get("User-Agent") or "")
                return self.need_auth()

            if path == "/api/cloud/backup/import":
                self.require_admin()
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = 0
                if length <= 0:
                    return self.fail("没有收到备份文件", 400)
                if length > 2 * 1024 * 1024 * 1024:
                    return self.fail("备份文件超过 2GB，无法导入", 400)
                tmp = tempfile.NamedTemporaryFile(prefix="homecloud-upload-", suffix=".zip", delete=False)
                tmp_path = tmp.name
                tmp.close()
                try:
                    got = 0
                    with open(tmp_path, "wb") as out:
                        while got < length:
                            chunk = self.rfile.read(min(CHUNK, length - got))
                            if not chunk:
                                break
                            out.write(chunk)
                            got += len(chunk)
                    if got != length:
                        return self.fail("备份文件上传不完整，请重试", 400)
                    result = self.cloud.restore_backup_zip(tmp_path)
                    return self.ok(**result)
                finally:
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass

            if path == "/api/avatar":
                ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                auth = self.cloud.auth
                account = (self.current_account() if auth and auth.enabled() else None) or AuthManager.ADMIN
                if ctype == "application/json":
                    data = self.read_json()
                    if str(data.get("action") or "") != "remove":
                        raise ValueError("不支持的请求")
                    for ext in (".png", ".jpg", ".webp", ".gif"):
                        try:
                            os.remove(os.path.join(AVATAR_DIR, avatar_key(account) + ext))
                        except OSError:
                            pass
                    return self.ok(avatar="")
                if ctype not in AVATAR_TYPES:
                    raise ValueError("头像只支持 PNG / JPG / WebP / GIF")
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = 0
                if length <= 0:
                    raise ValueError("没有收到图片")
                if length > 2 * 1024 * 1024:
                    raise ValueError("头像图片不能超过 2MB")
                raw = self.rfile.read(length)
                os.makedirs(AVATAR_DIR, exist_ok=True)
                for ext in (".png", ".jpg", ".webp", ".gif"):
                    try:
                        os.remove(os.path.join(AVATAR_DIR, avatar_key(account) + ext))
                    except OSError:
                        pass
                with open(os.path.join(AVATAR_DIR, avatar_key(account) + AVATAR_TYPES[ctype]), "wb") as f:
                    f.write(raw)
                return self.ok(avatar=avatar_url(account))
            if path == "/api/appearance":
                self.require_admin()
                data = self.read_json()
                color = str(data.get("color") or "").strip()
                icon = str(data.get("icon") or "cloud").strip()
                if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                    raise ValueError("颜色要写成 #RRGGBB")
                if icon not in APPEARANCE_ICONS:
                    raise ValueError("不支持的图标")
                theme = str(data.get("theme") or "default").strip()
                density = str(data.get("density") or "normal").strip()
                if theme not in APPEARANCE_THEMES:
                    raise ValueError("不支持的美化包")
                if density not in APPEARANCE_DENSITIES:
                    raise ValueError("不支持的界面尺寸")
                settings = load_settings()
                settings["appearance"] = {"color": color.lower(), "icon": icon,
                                          "theme": theme, "density": density}
                save_settings(settings)
                return self.ok(appearance=get_appearance())

            if path == "/api/favorites":
                self.require_write()
                data = self.read_json()
                return self.ok(**self.cloud.favorite_set(str(data.get("path") or ""),
                                                          str(data.get("action") or "toggle")))
            if path == "/api/recent":
                self.require_write()
                data = self.read_json()
                return self.ok(**self.cloud.recent_touch(str(data.get("path") or "")))
            if path == "/api/mkdirs":
                self.require_write()
                data = self.read_json()
                return self.ok(path=self.cloud.make_dirs(str(data.get("path") or "")))
            if path == "/api/text":
                self.require_write()
                data = self.read_json()
                return self.ok(file=self.cloud.save_text(str(data.get("path") or ""),
                                                         data.get("content") or ""))
            if path == "/api/version/restore":
                self.require_write()
                data = self.read_json()
                return self.ok(file=self.cloud.restore_version(str(data.get("path") or ""),
                                                               str(data.get("id") or "")))
            if path == "/api/upload":
                self.require_write()
                return self.handle_upload(q)
            if path == "/api/upload/chunk":
                self.require_write()
                return self.handle_upload_chunk(q)
            if path == "/api/system/autostart":
                self.require_admin()
                data = self.read_json()
                set_autostart(self.server, bool(data.get("enabled")))
                return self.ok(autostart=system_status(self.server)["autostart"])
            if path == "/api/system/trash":
                self.require_admin()
                data = self.read_json()
                try:
                    days = int(data.get("days") or 0)
                except (TypeError, ValueError):
                    raise ValueError("保留天数不合法")
                if days < 0 or days > 3650:
                    raise ValueError("保留天数要在 0 到 3650 之间")
                settings = load_settings()
                settings["trash_days"] = days
                save_settings(settings)
                if days > 0:
                    threading.Thread(target=self.cloud.purge_old_trash, args=(days,), daemon=True).start()
                return self.ok(trash_days=days)
            if path == "/api/system/root":
                self.require_admin()
                data = self.read_json()
                target = os.path.expanduser(str(data.get("root") or "").strip())
                if not target or not os.path.isabs(target):
                    raise ValueError("请填绝对路径，例如 /sdcard/我的云盘 或 /mnt/pc/云盘")
                try:
                    os.makedirs(target, exist_ok=True)
                    probe = os.path.join(target, ".hc-write-test")
                    with open(probe, "w", encoding="utf-8") as f:
                        f.write("ok")
                    os.remove(probe)
                except OSError as e:
                    raise ValueError("目录不可写：%s" % e)
                self.cloud._root = os.path.abspath(target)
                self.cloud._scope_root = None
                self.cloud._usage_cache = None
                try:
                    os.makedirs(os.path.join(self.cloud._root, TRASH), exist_ok=True)
                except OSError:
                    pass
                settings = load_settings()
                settings["root"] = self.cloud._root
                save_settings(settings)
                return self.ok(root=self.cloud._root, note="原目录里的文件不会自动迁移")
            if path == "/api/system/name":
                self.require_admin()
                data = self.read_json()
                name = str(data.get("name") or "").strip()
                if not name or len(name) > 24:
                    raise ValueError("云盘名称要 1-24 个字")
                settings = load_settings()
                settings["name"] = name
                save_settings(settings)
                self.cloud.name = name
                return self.ok(name=name)
            if path == "/api/server/cron":
                self.require_admin()
                data = self.read_json()
                action = str(data.get("action") or "create")
                if action == "create":
                    return self.ok(task=syspanel.create_cron(data))
                if action == "update":
                    return self.ok(task=syspanel.update_cron(str(data.get("id") or ""), data))
                if action == "delete":
                    syspanel.delete_cron(str(data.get("id") or ""))
                    return self.ok()
                if action == "run":
                    syspanel.run_cron(str(data.get("id") or ""))
                    return self.ok()
                if action == "toggle":
                    return self.ok(task=syspanel.set_cron_enabled(str(data.get("id") or ""),
                                                                   bool(data.get("enabled"))))
                raise ValueError("action 不合法")
            if path == "/api/server/terminal":
                self.require_admin()
                data = self.read_json()
                return self.ok(**syspanel.run_terminal(str(data.get("command") or ""),
                                                       data.get("timeout") or 20))
            if path == "/api/server/service":
                self.require_admin()
                data = self.read_json()
                return self.handle_server_service(str(data.get("action") or ""))
            if path == "/api/server/component":
                self.require_admin()
                data = self.read_json()
                return self.ok(**syspanel.install_component(str(data.get("name") or "")))
            if path == "/api/system/stop":
                self.require_admin()
                return self.stop_server_soon()
            if path == "/api/tunnel":
                self.require_admin()
                data = self.read_json()
                action = str(data.get("action") or "")
                if action == "start":
                    settings = load_settings()
                    settings["tunnel"] = {"enabled": True}
                    save_settings(settings)
                    self.server.tunnel.start()
                elif action == "stop":
                    settings = load_settings()
                    settings["tunnel"] = {"enabled": False}
                    save_settings(settings)
                    self.server.tunnel.stop()
                else:
                    raise ValueError("action 不合法")
                return self.ok(tunnel=self.server.tunnel.status())
            if path == "/api/share":
                self.require_write()
                data = self.read_json()
                rec = self.cloud.create_share(str(data.get("path") or ""), data.get("hours", 0),
                                              owner=self.current_account() or AuthManager.ADMIN,
                                              password=str(data.get("password") or ""),
                                              max_downloads=int(data.get("max_downloads") or 0))
                rec = dict(rec)
                rec.pop("pass_salt", None)
                if rec.pop("pass_hash", None):
                    rec["has_password"] = True
                rec["url"] = "/s/" + rec["token"]
                return self.ok(share=rec)
            if path == "/api/share/delete":
                self.require_write()
                data = self.read_json()
                return self.ok(deleted=self.cloud.delete_share(str(data.get("token") or "")))
            if path == "/api/tasks/offline":
                self.require_write()
                data = self.read_json()
                tasks = self.server.tasks
                account = self.current_account() or AuthManager.ADMIN
                admin = self.is_admin()
                action = str(data.get("action") or "add")
                if action == "add":
                    task = tasks.start_offline(str(data.get("url") or ""),
                                               str(data.get("dest") or ""),
                                               str(data.get("mode") or "auto"), account)
                    return self.ok(task=task)
                if action == "cancel":
                    return self.ok(task=tasks.cancel_offline(str(data.get("id") or ""), account, admin))
                if action == "remove":
                    tasks.remove_offline(str(data.get("id") or ""), account, admin)
                    return self.ok()
                raise ValueError("action 不合法")
            if path == "/api/tasks/extract":
                self.require_write()
                data = self.read_json()
                task = self.server.tasks.start_extract(str(data.get("path") or ""),
                                                       str(data.get("dest") or ""),
                                                       self.current_account() or AuthManager.ADMIN)
                return self.ok(task=task)
            if path == "/api/users":
                self.require_admin()
                data = self.read_json()
                auth = self.cloud.auth
                if auth is None:
                    raise ValueError("鉴权模块不可用")
                action = str(data.get("action") or "")
                if action == "add":
                    if not auth.enabled_owner():
                        raise ValueError("请先去「访问密码」设置管理员密码")
                    user = auth.add_user(str(data.get("name") or ""),
                                          str(data.get("password") or ""),
                                          str(data.get("root") or ""),
                                          bool(data.get("readonly")))
                    return self.ok(user={"name": user["name"], "root": user["root"],
                                          "readonly": user["readonly"]})
                if action == "delete":
                    auth.delete_user(str(data.get("name") or ""))
                    return self.ok()
                if action == "update":
                    readonly = data.get("readonly")
                    final = auth.update_user(str(data.get("name") or ""),
                                             str(data.get("new_name") or "") or None,
                                             str(data.get("password") or "") or None,
                                             None if readonly is None else bool(readonly))
                    return self.ok(name=final)
                raise ValueError("action 不合法")
            if path == "/api/photo":
                self.require_admin()
                data = self.read_json()
                return self.ok(photo=photo_backup_update(data, self.cloud))
            if path == "/api/backup/guest":
                self.require_admin()
                data = self.read_json()
                action = str(data.get("action") or "create")
                if action == "delete":
                    token = str(data.get("token") or "").strip()
                    if not token:
                        raise ValueError("缺少邀请 token")
                    return self.ok(deleted=bool(self.cloud.delete_guest(token)))
                rec = self.cloud.create_guest(str(data.get("label") or "").strip(),
                                             data.get("hours") or 0,
                                             str(data.get("password") or "").strip())
                return self.ok(guest=rec)
            if path == "/api/backup/share":
                self.require_admin()
                data = self.read_json()
                action = str(data.get("action") or "create")
                if action == "delete":
                    token = str(data.get("token") or "").strip()
                    if not token:
                        raise ValueError("缺少分享 token")
                    return self.ok(deleted=bool(self.cloud.delete_backup_share(token)))
                snapshot = str(data.get("snapshot") or "").strip()
                if not snapshot:
                    raise ValueError("缺少快照 id")
                if backup_engine is None:
                    raise ValueError("备份引擎缺失")
                settings, cfg = backup_settings()
                device = str(data.get("device") or cfg.get("device") or "我的手机")
                try:
                    backup_engine.load_manifest(settings.get("root") or "", device, snapshot)
                except Exception:
                    raise ValueError("备份不存在")
                try:
                    max_downloads = int(data.get("max_downloads") or 0)
                except (TypeError, ValueError):
                    max_downloads = 0
                rec = self.cloud.create_backup_share(snapshot, device, data.get("hours") or 0,
                                                     str(data.get("password") or "").strip(),
                                                     max_downloads)
                return self.ok(share=rec)
            if path == "/api/backup/settings":
                self.require_admin()
                data = self.read_json()
                return self.ok(backup=backup_update(data, self.cloud))
            if path == "/api/backup/restore":
                self.require_admin()
                data = self.read_json()
                sid = str(data.get("snapshot") or "").strip()
                if not sid:
                    raise ValueError("缺少快照 id")
                dest = str(data.get("dest") or "").strip()
                if not dest:
                    dest = "/sdcard/恢复_" + time.strftime("%Y%m%d_%H%M%S")
                if not os.path.isabs(dest):
                    dest = "/sdcard/" + dest
                if not (dest.startswith("/sdcard/") or dest.startswith("/storage/")):
                    raise ValueError("恢复目录必须在 /sdcard 或 /storage 下")
                if backup_engine is None:
                    raise ValueError("备份引擎缺失")
                settings, cfg = backup_settings()
                result = backup_engine.restore_snapshot(settings.get("root") or "",
                                                         cfg.get("device") or "我的手机", sid, dest)
                return self.ok(restore=result)
            if path in ("/api/mkdir", "/api/rename", "/api/delete", "/api/transfer",
                        "/api/trash/restore", "/api/trash/purge", "/api/trash/empty"):
                self.require_write()
                data = self.read_json()
                if path == "/api/mkdir":
                    name = self.cloud.make_dir(str(data.get("path") or ""), str(data.get("name") or ""))
                    return self.ok(name=name)
                if path == "/api/rename":
                    name = self.cloud.rename(str(data.get("path") or ""), str(data.get("name") or ""))
                    return self.ok(name=name)
                if path == "/api/delete":
                    rels = data.get("paths") or []
                    if not isinstance(rels, list):
                        raise ValueError("参数错误")
                    return self.ok(moved=self.cloud.delete_many([str(x) for x in rels]))
                if path == "/api/transfer":
                    paths = data.get("paths") or []
                    if not isinstance(paths, list) or not paths:
                        raise ValueError("请先选择要移动或复制的文件")
                    mode = str(data.get("mode") or "copy")
                    if mode not in ("copy", "move"):
                        raise ValueError("操作不支持")
                    dest = str(data.get("dest") or "")
                    n = self.cloud.transfer_many([str(x) for x in paths], dest, mode)
                    return self.ok(count=n, mode=mode)
                if path == "/api/trash/restore":
                    ids = data.get("ids") or []
                    if not isinstance(ids, list):
                        raise ValueError("参数错误")
                    return self.ok(restored=self.cloud.trash_restore([str(x) for x in ids]))
                if path == "/api/trash/purge":
                    ids = data.get("ids") or []
                    if not isinstance(ids, list):
                        raise ValueError("参数错误")
                    return self.ok(purged=self.cloud.trash_purge([str(x) for x in ids]))
                if path == "/api/trash/empty":
                    self.cloud.trash_empty()
                    return self.ok()
            return self.fail("接口不存在", 404)
        except PermissionError as e:
            return self.fail(str(e), 403)
        except ValueError as e:
            return self.fail(str(e), 400)
        except Exception as e:
            sys.stderr.write("[%s] POST %s 出错: %r\n" % (now_str(), self.path, e))
            return self.fail("服务器出错：%s" % e, 500)

    def server_service_status(self):
        httpd = self.server
        settings = load_settings()
        tunnel = getattr(httpd, "tunnel", None)
        try:
            tun = tunnel.status() if tunnel is not None else {}
        except Exception as e:
            tun = {"state": "error", "error": str(e)[:200]}
        pid = syspanel.daemon_pid()
        port = int(getattr(tunnel, "port", 8899) or 8899)
        return {
            "cloud": {
                "running": True,
                "port": port,
                "uptime": int(time.time() - getattr(httpd, "started_at", time.time())),
                "version": VERSION,
                "name": self.cloud.name,
                "root": self.cloud.root,
            },
            "daemon": {"running": bool(pid), "pid": pid,
                       "autostart": bool(settings.get("autostart"))},
            "tunnel": tun,
        }

    def handle_server_service(self, action):
        httpd = self.server
        settings = load_settings()
        tunnel = getattr(httpd, "tunnel", None)
        port = int(getattr(tunnel, "port", 8899) or 8899)
        if action in ("tunnel_start", "tunnel_stop"):
            enabled = action == "tunnel_start"
            settings["tunnel"] = {"enabled": enabled}
            save_settings(settings)
            if tunnel is not None:
                if enabled:
                    tunnel.start()
                else:
                    tunnel.stop()
            return self.ok(services=self.server_service_status())
        if action == "daemon_start":
            if not settings.get("autostart"):
                raise ValueError("先把开机自启打开，守护进程才会常驻")
            if syspanel.daemon_pid():
                raise ValueError("守护进程已经在运行")
            syspanel.start_daemon()
            time.sleep(1.0)
            return self.ok(services=self.server_service_status())
        if action == "daemon_stop":
            syspanel.stop_daemon()
            time.sleep(0.5)
            return self.ok(services=self.server_service_status())
        if action in ("autostart_on", "autostart_off"):
            settings["autostart"] = action == "autostart_on"
            # 先写盘再拉守护进程：否则新守护进程读到旧的 autostart=false 会立刻退出
            save_settings(settings)
            if action == "autostart_on" and not syspanel.daemon_pid():
                try:
                    syspanel.start_daemon()
                    time.sleep(0.8)
                except Exception:
                    pass
            return self.ok(services=self.server_service_status())
        if action == "restart_server":
            if syspanel.daemon_pid() and settings.get("autostart"):
                self.restart_server_soon()
                return self.ok(restarting=True, message="守护进程会在 10 秒内重新拉起")
            syspanel.spawn_restart_helper(port, self.cloud.root, bool(settings.get("autostart")))
            self.restart_server_soon()
            return self.ok(restarting=True, message="正在重启，几秒后自动恢复")
        if action == "stop_server":
            return self.stop_server_soon()
        raise ValueError("action 不合法")

    def restart_server_soon(self):
        """重启云盘服务（不动守护进程）：先关隧道再关 HTTP，由守护进程或后台助手重新拉起。"""
        httpd = self.server

        def _run():
            time.sleep(0.35)
            try:
                tunnel = getattr(httpd, "tunnel", None)
                if tunnel is not None:
                    tunnel.stop()
            except Exception:
                pass
            try:
                httpd.shutdown()
            except Exception:
                try:
                    os.kill(os.getpid(), signal.SIGTERM)
                except Exception:
                    os._exit(0)
            os._exit(0)

        threading.Thread(target=_run, daemon=True).start()

    def stop_server_soon(self):
        """停止云盘服务：先停守护进程（防止被拉起），再关隧道、关 HTTP 服务并退出。"""
        try:
            daemon_pid = int(open(DAEMON_PID_FILE, "r", encoding="utf-8").read().strip())
            os.kill(daemon_pid, signal.SIGTERM)
        except Exception:
            pass
        httpd = self.server

        def _run():
            time.sleep(0.35)
            try:
                tunnel = getattr(httpd, "tunnel", None)
                if tunnel is not None:
                    tunnel.stop()
            except Exception:
                pass
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
            os._exit(0)

        threading.Thread(target=_run, daemon=True).start()
        return self.ok(stopped=True)

    def handle_upload(self, q):
        abs_dir, _ = self.cloud.safe(q.get("path", [""])[0])
        if not os.path.isdir(abs_dir):
            raise ValueError("目标文件夹不存在")
        name = urllib.parse.unquote(self.headers.get("X-File-Name", "") or "")
        name = safe_name(name)
        try:
            total = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            total = 0
        if total <= 0:
            raise ValueError("空文件，未上传")
        dest = self.cloud.dedupe(abs_dir, name)
        tmp = dest + ".hcpart-" + uuid.uuid4().hex
        got = 0
        try:
            with open(tmp, "wb") as f:
                while got < total:
                    chunk = self.rfile.read(min(CHUNK, total - got))
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
            if got != total:
                raise ValueError("上传中断，请重试")
            os.replace(tmp, dest)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        self.cloud._usage_cache = None
        self.ok(name=os.path.basename(dest), size=total)

    def handle_upload_chunk(self, q):
        """分片上传：支持断点续传。客户端按 offset 逐片上传，最后一片自动合并。"""
        abs_dir, _ = self.cloud.safe(q.get("path", [""])[0])
        if not os.path.isdir(abs_dir):
            raise ValueError("目标文件夹不存在")
        upload_id = q.get("upload", [""])[0]
        if not re.fullmatch(r"[0-9a-f]{32}", upload_id):
            raise ValueError("上传任务不合法")
        name = safe_name(urllib.parse.unquote(self.headers.get("X-File-Name", "") or ""))
        try:
            offset = int(q.get("offset", ["0"])[0])
            total = int(self.headers.get("X-Upload-Total") or "0")
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("分片参数不合法")
        tmp = os.path.join(abs_dir, ".hcpart-" + upload_id)
        if total == 0 and n == 0:
            open(tmp, "wb").close()
            dest = self.cloud.dedupe(abs_dir, name)
            os.replace(tmp, dest)
            self.cloud._usage_cache = None
            return self.ok(done=True, received=0, total=0, name=os.path.basename(dest))
        if n <= 0:
            raise ValueError("空分片")
        cur = os.path.getsize(tmp) if os.path.exists(tmp) else 0
        if offset > cur:
            raise ValueError("断点位置不对")
        if offset < cur:
            return self.ok(done=(total > 0 and cur >= total), received=cur, total=total)
        with open(tmp, "ab") as f:
            got = 0
            while got < n:
                chunk = self.rfile.read(min(CHUNK, n - got))
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
        if got != n:
            raise ValueError("分片不完整，请重试")
        cur += n
        if total > 0 and cur >= total:
            dest = self.cloud.dedupe(abs_dir, name)
            os.replace(tmp, dest)
            self.cloud._usage_cache = None
            return self.ok(done=True, received=cur, total=total, name=os.path.basename(dest))
        return self.ok(done=False, received=cur, total=total)


def get_lan_ips():
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            ips.append(ip)
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def default_root():
    if os.path.isdir("/sdcard"):
        return "/sdcard/我的云盘"
    return os.path.join(APP_DIR, "storage")


def main():
    env = os.environ
    parser = argparse.ArgumentParser(description="我的云盘 HomeCloud —— 家庭局域网网盘")
    parser.add_argument("--root", default=env.get("HC_ROOT") or default_root(),
                        help="存储目录（默认 /sdcard/我的云盘 或 ./storage）")
    parser.add_argument("--port", type=int, default=int(env.get("HC_PORT") or 8899), help="端口，默认 8899")
    parser.add_argument("--host", default=env.get("HC_HOST") or "0.0.0.0", help="监听地址，默认 0.0.0.0")
    parser.add_argument("--password", default=env.get("HC_PASSWORD") or "", help="访问口令；留空则局域网内免密")
    parser.add_argument("--name", default=env.get("HC_NAME") or "我的云盘", help="云盘名字")
    parser.add_argument("--verbose", action="store_true", help="打印每个请求日志")
    parser.add_argument("--show-ip", action="store_true",
                        help="在终端打印真实局域网地址（默认打码成 192.168.×.×××）")
    args = parser.parse_args()

    if not os.path.exists(os.path.join(APP_DIR, "static", "index.html")):
        print("缺少 static/index.html，请确认文件完整。")
        sys.exit(1)

    settings = load_settings()
    auth = AuthManager(settings)
    if args.password:
        auth.set_password(args.password)
    saved_name = str(settings.get("name") or "").strip()
    cloud = Cloud(args.root, name=(saved_name or args.name), auth=auth)
    try:
        httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as e:
        print("端口 %d 启动失败：%s" % (args.port, e))
        print("可以换个端口，例如：python3 server.py --port 8900")
        sys.exit(1)
    httpd.cloud = cloud
    httpd.verbose = args.verbose
    httpd.daemon_threads = True
    httpd.started_at = time.time()
    httpd.tunnel = TunnelManager(args.port)
    httpd.tasks = TaskCenter(cloud)
    threading.Thread(target=backup_loop, args=(cloud,), daemon=True).start()
    threading.Thread(target=trash_auto_loop, args=(cloud,), daemon=True).start()
    syspanel.start_background()
    try:
        settings = load_settings()
        settings["root"] = cloud.root
        settings["port"] = args.port
        save_settings(settings)
        tunnel_on = bool(settings.get("tunnel", {}).get("enabled"))
    except Exception:
        tunnel_on = False

    print("=" * 50)
    print("  我的云盘 HomeCloud 已启动（家庭局域网）")
    print("=" * 50)
    print(" 存储目录 :", cloud.root)
    print(" 云盘名称 :", cloud.name)
    if auth.enabled():
        print(" 访问口令 : 已开启（可在「系统设置」里修改/关闭）")
    for ip in get_lan_ips():
        if args.show_ip:
            print(" 电脑访问 : http://%s:%d" % (ip, args.port))
        else:
            print(" 电脑访问 : http://%s:%d  （地址已打码，加 --show-ip 显示真实地址）"
                  % (mask_ip(ip), args.port))
    print(" 本机访问 : http://127.0.0.1:%d" % args.port)
    print(" 系统设置 : http://127.0.0.1:%d/#/system （开机自启 / 内网穿透 / 访问密码）" % args.port)
    print(" WebDAV  : http://127.0.0.1:%d/webdav （电脑可映射成网络驱动器）" % args.port)
    if tunnel_on:
        print(" 内网穿透 : 已开启，公网地址见「系统设置」页面")
    print(" 按 Ctrl+C 停止。仅建议在家庭局域网内使用，不要直接暴露到公网。")
    sys.stdout.flush()
    if tunnel_on:
        httpd.tunnel.start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
