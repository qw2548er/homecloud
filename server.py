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
import hashlib
import json
import mimetypes
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")
TRASH = ".trash"
CHUNK = 1 << 20
VERSION = "1.0.0"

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


def entry_of(abs_path, name, is_dir):
    try:
        st = os.stat(abs_path)
        size = 0 if is_dir else st.st_size
        mtime = int(st.st_mtime)
    except OSError:
        size, mtime = 0, 0
    return {
        "name": name,
        "is_dir": is_dir,
        "size": size,
        "mtime": mtime,
        "kind": classify(name, is_dir),
        "ext": ext_of(name),
    }


def safe_name(name):
    name = (name or "").strip().replace("\\", "/").split("/")[-1]
    if not name or name in (".", "..") or "\x00" in name:
        raise ValueError("文件名不合法")
    return name


class Cloud:
    def __init__(self, root, name="我的云盘", password=""):
        self.root = os.path.abspath(root)
        self.name = name
        self.password = password
        self.token = hashlib.sha256(("homecloud|" + password).encode()).hexdigest() if password else ""
        self._usage_lock = threading.Lock()
        self._usage_cache = None
        self._usage_ts = 0
        os.makedirs(self.root, exist_ok=True)
        os.makedirs(os.path.join(self.root, TRASH), exist_ok=True)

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
            if name == TRASH:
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
        scanned = 0
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d != TRASH and not d.startswith(".hcpart-")]
            rel_base = os.path.relpath(base, self.root)
            rel_base = "" if rel_base == "." else rel_base.replace(os.sep, "/")
            for name in dirs + files:
                if kw in name.lower():
                    abs_p = os.path.join(base, name)
                    e = entry_of(abs_p, name, name in dirs)
                    e["path"] = (rel_base + "/" + name) if rel_base else name
                    e["dir"] = rel_base
                    results.append(e)
                    if len(results) >= 300:
                        return results
            scanned += len(dirs) + len(files)
            if scanned > 60000:
                break
        results.sort(key=lambda e: e["mtime"], reverse=True)
        return results

    def collect(self, kind):
        """按类型收集整个云盘里的文件（图片/视频/文档/音频）。"""
        results = []
        scanned = 0
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d != TRASH and not d.startswith(".hcpart-")]
            rel_base = os.path.relpath(base, self.root)
            rel_base = "" if rel_base == "." else rel_base.replace(os.sep, "/")
            for name in files:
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
                    if f.startswith(".hcpart-"):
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

    def zip_dir(self, rel):
        abs_p, rel_norm = self.safe(rel)
        if not os.path.isdir(abs_p):
            return None
        tmp = tempfile.NamedTemporaryFile(prefix="homecloud-", suffix=".zip", delete=False)
        tmp.close()
        with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            base = abs_p
            for root, dirs, files in os.walk(base):
                for d in dirs:
                    dp = os.path.join(root, d)
                    z.writestr(os.path.relpath(dp, base).replace(os.sep, "/") + "/", "")
                for fn in files:
                    fp = os.path.join(root, fn)
                    arc = os.path.relpath(fp, base).replace(os.sep, "/")
                    try:
                        z.write(fp, arc)
                    except OSError:
                        pass
        name = (os.path.basename(abs_p) or "云盘文件夹") + ".zip"
        return tmp.name, name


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
        if not self.cloud.password:
            return True
        cookie = self.headers.get("Cookie", "") or ""
        return ("hc_auth=" + self.cloud.token) in cookie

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
        try:
            with open(abs_path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(CHUNK, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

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
                    return self.send_bytes(f.read(), "text/html; charset=utf-8")
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if path.startswith("/static/"):
                return self.serve_static(path[len("/static/"):])

            # 登录状态先于鉴权判断，未登录时前端靠它显示登录框
            if path == "/api/ping":
                return self.json({"ok": True, "name": self.cloud.name, "version": VERSION,
                                  "auth_required": bool(self.cloud.password)})

            if not self.authorized():
                return self.need_auth()

            if path == "/api/list":
                rel, entries = self.cloud.list_dir(q.get("path", [""])[0])
                return self.json({"ok": True, "path": rel, "entries": entries,
                                  "usage": self.cloud.usage()})
            if path == "/api/search":
                return self.json({"ok": True, "entries": self.cloud.search(q.get("q", [""])[0])})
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

    def do_POST(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            q = urllib.parse.parse_qs(parsed.query)

            if path == "/api/login":
                data = self.read_json()
                pwd = str(data.get("password") or "")
                if not self.cloud.password:
                    return self.ok(no_password=True)
                if hashlib.sha256(("homecloud|" + pwd).encode()).hexdigest() == self.cloud.token:
                    self.send_response(200)
                    body = json.dumps({"ok": True}).encode()
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Set-Cookie",
                                     "hc_auth=%s; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax"
                                     % self.cloud.token)
                    self.end_headers()
                    self.wfile.write(body)
                    return
                return self.fail("密码不对", 403)
            if path == "/api/logout":
                self.send_response(200)
                body = json.dumps({"ok": True}).encode()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Set-Cookie", "hc_auth=; Path=/; Max-Age=0")
                self.end_headers()
                self.wfile.write(body)
                return

            if not self.authorized():
                return self.need_auth()

            if path == "/api/upload":
                return self.handle_upload(q)
            if path in ("/api/mkdir", "/api/rename", "/api/delete",
                        "/api/trash/restore", "/api/trash/purge", "/api/trash/empty"):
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
        except ValueError as e:
            return self.fail(str(e), 400)
        except Exception as e:
            sys.stderr.write("[%s] POST %s 出错: %r\n" % (now_str(), self.path, e))
            return self.fail("服务器出错：%s" % e, 500)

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
    parser = argparse.ArgumentParser(description="我的云盘 HomeCloud —— 家庭局域网网盘")
    parser.add_argument("--root", default=default_root(), help="存储目录（默认 /sdcard/我的云盘 或 ./storage）")
    parser.add_argument("--port", type=int, default=8899, help="端口，默认 8899")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址，默认 0.0.0.0")
    parser.add_argument("--password", default="", help="访问口令；留空则局域网内免密")
    parser.add_argument("--name", default="我的云盘", help="云盘名字")
    parser.add_argument("--verbose", action="store_true", help="打印每个请求日志")
    args = parser.parse_args()

    if not os.path.exists(os.path.join(APP_DIR, "static", "index.html")):
        print("缺少 static/index.html，请确认文件完整。")
        sys.exit(1)

    cloud = Cloud(args.root, name=args.name, password=args.password)
    try:
        httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as e:
        print("端口 %d 启动失败：%s" % (args.port, e))
        print("可以换个端口，例如：python3 server.py --port 8900")
        sys.exit(1)
    httpd.cloud = cloud
    httpd.verbose = args.verbose
    httpd.daemon_threads = True

    print("=" * 50)
    print("  我的云盘 HomeCloud 已启动（家庭局域网）")
    print("=" * 50)
    print(" 存储目录 :", cloud.root)
    print(" 云盘名称 :", cloud.name)
    if cloud.password:
        print(" 访问口令 : 已开启")
    for ip in get_lan_ips():
        print(" 电脑访问 : http://%s:%d" % (ip, args.port))
    print(" 本机访问 : http://127.0.0.1:%d" % args.port)
    print(" 按 Ctrl+C 停止。仅建议在家庭局域网内使用，不要直接暴露到公网。")
    sys.stdout.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
