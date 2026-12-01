# -*- coding: utf-8 -*-
"""HomeCloud 任务中心：离线下载（直链 + BT/磁力）与在线解压。

由 server.py 引入，实例挂在 httpd.tasks 上，供 /api/tasks 系列接口调用。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
import zipfile

CHUNK = 1 << 20
MAX_ARCHIVE_TOTAL = 8 * 1024 * 1024 * 1024
ARIA2_RPC = "http://127.0.0.1:6800/jsonrpc"
ARIA2_SECRET = "homecloud"
ZIP_EXT = (".zip", ".jar", ".mrpack", ".apk", ".xpi", ".whl")
TAR_EXT = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HomeCloud/1.5"


def _now():
    return int(time.time())


class TaskCenter:
    def __init__(self, cloud):
        self.cloud = cloud
        self.lock = threading.Lock()
        self.offline = {}
        self.extract = {}
        self.aria2_proc = None
        self.aria2_lock = threading.Lock()

    # ---------------- 通用 ----------------
    def _list_of(self, store):
        with self.lock:
            items = sorted(store.values(), key=lambda t: t.get("created_at", 0), reverse=True)
            return [dict(item) for item in items[:60]]

    def status(self):
        return {"offline": self._list_of(self.offline), "extract": self._list_of(self.extract)}

    def _new_id(self):
        return uuid.uuid4().hex[:12]

    def _require_write(self, account, readonly):
        if readonly:
            raise PermissionError("只读账号不能创建任务")

    # ---------------- 离线下载 ----------------
    def start_offline(self, url, dest_rel, mode, account):
        url = (url or "").strip()
        if not url:
            raise ValueError("请填写下载链接")
        if not re.match(r"^(https?://|magnet:\?|thunder://)", url, re.I):
            raise ValueError("只支持 http(s) 直链或 magnet/thunder 磁力链接")
        if re.match(r"^magnet:\?|^thunder://", url, re.I):
            if mode not in ("bt", "auto"):
                raise ValueError("磁力链接请用 BT 模式")
            mode = "bt"
        else:
            mode = "http"
        dest_abs, dest_rel_norm = self.cloud.safe(dest_rel or "")
        if not os.path.isdir(dest_abs):
            try:
                os.makedirs(dest_abs, exist_ok=True)
            except OSError:
                raise ValueError("保存目录不存在")
        tid = self._new_id()
        task = {
            "id": tid, "kind": "offline", "mode": mode, "url": url, "name": "",
            "dest": dest_rel_norm, "state": "waiting", "done": 0, "total": 0, "speed": 0,
            "error": "", "owner": account, "created_at": _now(), "cancel": False,
            "gid": "",
        }
        with self.lock:
            self.offline[tid] = task
        target = self._offline_run_bt if mode == "bt" else self._offline_run_http
        threading.Thread(target=target, args=(task,), daemon=True).start()
        return dict(task)

    def cancel_offline(self, tid, account, is_admin):
        with self.lock:
            task = self.offline.get(tid)
        if not task:
            raise ValueError("任务不存在")
        if not is_admin and task.get("owner") != account:
            raise PermissionError("只能操作自己的任务")
        task["cancel"] = True
        gid = task.get("gid")
        if gid:
            try:
                self._aria2_call("aria2.remove", [gid])
                self._aria2_call("aria2.removeDownloadResult", [gid])
            except Exception:
                pass
        if task.get("state") in ("waiting", "running"):
            task["state"] = "canceled"
        return dict(task)

    def remove_offline(self, tid, account, is_admin):
        with self.lock:
            task = self.offline.pop(tid, None)
        if not task:
            raise ValueError("任务不存在")
        if not is_admin and task.get("owner") != account:
            raise PermissionError("只能操作自己的任务")
        task["cancel"] = True
        gid = task.get("gid")
        if gid:
            try:
                self._aria2_call("aria2.remove", [gid])
                self._aria2_call("aria2.removeDownloadResult", [gid])
            except Exception:
                pass
        return {"ok": True}

    def _offline_run_http(self, task):
        tid = task["id"]
        dest_abs, _ = self.cloud.safe(task.get("dest") or "")
        tmp = os.path.join(dest_abs, ".hcpart-offline-" + tid)
        name = ""
        try:
            task["state"] = "running"
            for attempt in range(4):
                if task.get("cancel"):
                    raise RuntimeError("已取消")
                try:
                    downloaded = os.path.getsize(tmp) if os.path.exists(tmp) else 0
                    headers = {"User-Agent": USER_AGENT}
                    if downloaded:
                        headers["Range"] = "bytes=%d-" % downloaded
                    req = urllib.request.Request(task["url"], headers=headers)
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        status = getattr(resp, "status", 200)
                        if downloaded and status != 206:
                            downloaded = 0
                        if not name:
                            name = self._filename_from(resp, task["url"], tid)
                            task["name"] = name
                        length = int(resp.headers.get("Content-Length") or 0)
                        task["total"] = length + (downloaded if status == 206 else 0)
                        with open(tmp, "ab" if downloaded else "wb") as out:
                            started = time.time()
                            last = downloaded
                            task["done"] = downloaded
                            while True:
                                if task.get("cancel"):
                                    raise RuntimeError("已取消")
                                buf = resp.read(CHUNK)
                                if not buf:
                                    break
                                out.write(buf)
                                task["done"] += len(buf)
                                now = time.time()
                                if now - started > 1:
                                    task["speed"] = int((task["done"] - last) / (now - started))
                                    started, last = now, task["done"]
                    if task["total"] and task["done"] < task["total"]:
                        raise RuntimeError("下载不完整，重试")
                    raise StopIteration
                except StopIteration:
                    break
                except RuntimeError:
                    raise
                except Exception as e:
                    task["error"] = "连接出错：%s" % (str(e)[:120],)
                    if attempt >= 3:
                        raise
                    time.sleep(2 + attempt)
            if task.get("cancel"):
                raise RuntimeError("已取消")
            if not name:
                name = "download-" + tid
            final = self.cloud.dedupe(dest_abs, name)
            os.replace(tmp, final)
            with self.lock:
                task["name"] = os.path.basename(final)
                task["state"] = "done"
                task["speed"] = 0
                if not task["total"]:
                    task["total"] = task["done"]
            self.cloud._usage_cache = None
        except Exception as e:
            task["state"] = "canceled" if task.get("cancel") else "error"
            task["error"] = (task.get("error") or str(e))[:300]
            task["speed"] = 0
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass

    def _filename_from(self, resp, url, tid):
        disp = resp.headers.get("Content-Disposition") or ""
        match = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", disp, re.I)
        if not match:
            match = re.search(r'filename="?([^";]+)"?', disp, re.I)
        if match:
            try:
                return os.path.basename(urllib.parse.unquote(match.group(1).strip()))
            except Exception:
                pass
        path = urllib.parse.unquote(urllib.parse.urlparse(url).path or "")
        base = os.path.basename(path)
        if base:
            return base
        return "download-" + tid

    # ---------------- BT / 磁力 ----------------
    def _ensure_aria2(self):
        with self.aria2_lock:
            if self.aria2_proc and self.aria2_proc.poll() is None:
                return
            aria2c = shutil.which("aria2c")
            if not aria2c:
                raise RuntimeError("BT/磁力需要 aria2，请在终端执行 apt install aria2")
            cmd = [aria2c, "--enable-rpc", "--rpc-listen-port=6800", "--rpc-secret=" + ARIA2_SECRET,
                   "--rpc-listen-all=false", "--seed-time=0", "--bt-stop-timeout=3600",
                   "--max-connection-per-server=16", "--split=16", "--file-allocation=none",
                   "--summary-interval=0", "--quiet=true", "--continue=true"]
            self.aria2_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            time.sleep(1.2)

    def _aria2_call(self, method, params):
        body = json.dumps({"jsonrpc": "2.0", "id": "hc", "method": method,
                           "params": ["token:" + ARIA2_SECRET] + list(params)}).encode()
        req = urllib.request.Request(ARIA2_RPC, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
        if "error" in data:
            raise RuntimeError(data["error"].get("message") or "aria2 错误")
        return data.get("result")

    def _offline_run_bt(self, task):
        try:
            self._ensure_aria2()
            task["state"] = "running"
            dest_abs, _ = self.cloud.safe(task.get("dest") or "")
            gid = self._aria2_call("aria2.addUri", [[task["url"]], {
                "dir": dest_abs, "seed-time": "0", "bt-stop-timeout": "3600"}])
            task["gid"] = gid
            while True:
                if task.get("cancel"):
                    raise RuntimeError("已取消")
                info = self._aria2_call("aria2.tellStatus", [gid, [
                    "status", "completedLength", "totalLength", "downloadSpeed",
                    "files", "errorMessage", "bittorrent"]])
                status = info.get("status")
                task["done"] = int(info.get("completedLength") or 0)
                task["total"] = int(info.get("totalLength") or 0)
                task["speed"] = int(info.get("downloadSpeed") or 0)
                files = info.get("files") or []
                if files:
                    path = files[0].get("path") or ""
                    if path:
                        task["name"] = os.path.basename(path.rstrip("/")) or task["name"]
                if status == "complete":
                    task["state"] = "done"
                    task["speed"] = 0
                    self._aria2_call("aria2.removeDownloadResult", [gid])
                    self.cloud._usage_cache = None
                    return
                if status == "error":
                    raise RuntimeError(info.get("errorMessage") or "下载失败")
                if status == "removed":
                    raise RuntimeError("已取消")
                time.sleep(2)
        except Exception as e:
            task["state"] = "canceled" if task.get("cancel") else "error"
            task["error"] = (str(e) or "BT 下载失败")[:300]
            task["speed"] = 0

    # ---------------- 在线解压 ----------------
    def start_extract(self, rel, dest_rel, account):
        src_abs, src_rel = self.cloud.safe(rel)
        if not os.path.isfile(src_abs):
            raise ValueError("文件不存在")
        name = os.path.basename(src_abs)
        ext = self._archive_ext(name)
        if not ext:
            raise ValueError("暂不支持这种压缩格式（支持 zip/tar/7z/rar）")
        base = name
        for suffix in (ext,):
            if base.lower().endswith(suffix.lower()):
                base = base[: -len(suffix)]
                break
        base = base or "解压结果"
        if dest_rel:
            dest_abs, dest_rel_norm = self.cloud.safe(dest_rel)
        else:
            parent_rel = os.path.dirname(src_rel.replace("\\", "/"))
            dest_abs_parent, _ = self.cloud.safe(parent_rel)
            dest_abs = os.path.join(dest_abs_parent, base)
            dest_rel_norm = (parent_rel + "/" + base).strip("/") if parent_rel else base
        if os.path.exists(dest_abs):
            dest_abs = self.cloud.dedupe(os.path.dirname(dest_abs), os.path.basename(dest_abs))
            dest_rel_norm = self.cloud.safe(os.path.relpath(dest_abs, self.cloud.root).replace(os.sep, "/"))[1]
        os.makedirs(dest_abs, exist_ok=True)
        tid = self._new_id()
        task = {"id": tid, "kind": "extract", "name": name, "state": "waiting",
                "path": src_rel, "dest": dest_rel_norm, "done": 0, "total": 0,
                "error": "", "owner": account, "created_at": _now()}
        with self.lock:
            self.extract[tid] = task
        threading.Thread(target=self._extract_run, args=(task,), daemon=True).start()
        return dict(task)

    def _archive_ext(self, name):
        lower = name.lower()
        for ext in TAR_EXT:
            if lower.endswith(ext):
                return ext
        if lower.endswith(ZIP_EXT):
            return os.path.splitext(name)[1].lower()
        if lower.endswith(".7z"):
            return ".7z"
        if lower.endswith(".rar"):
            return ".rar"
        return None

    def _extract_run(self, task):
        src_abs, _ = self.cloud.safe(task["path"])
        dest_abs, _ = self.cloud.safe(task["dest"])
        ext = self._archive_ext(os.path.basename(src_abs))
        try:
            task["state"] = "running"
            if ext in ZIP_EXT:
                with zipfile.ZipFile(src_abs) as zf:
                    infos = zf.infolist()
                    task["total"] = len(infos)
                    for info in infos:
                        if len(infos) > 200000:
                            raise RuntimeError("压缩包文件太多，已中止")
                        self._extract_one_zip(zf, info, dest_abs, task)
            elif ext in TAR_EXT:
                with tarfile.open(src_abs, "r:*") as tf:
                    members = tf.getmembers()
                    task["total"] = len(members)
                    for member in members:
                        self._extract_one_tar(tf, member, dest_abs, task)
            elif ext == ".7z":
                if not shutil.which("7z"):
                    raise RuntimeError("解压 7z 需要 7z 命令，请在终端安装 p7zip-full")
                subprocess.run(["7z", "x", "-y", "-o" + dest_abs, src_abs],
                               capture_output=True, text=True, timeout=3600, check=False)
                task["done"] = task["total"] = self._count_files(dest_abs)
            elif ext == ".rar":
                if not shutil.which("unrar"):
                    raise RuntimeError("解压 rar 需要 unrar 命令")
                subprocess.run(["unrar", "x", "-o+", src_abs, dest_abs + "/"],
                               capture_output=True, text=True, timeout=3600, check=False)
                task["done"] = task["total"] = self._count_files(dest_abs)
            else:
                raise RuntimeError("不支持的格式")
            task["state"] = "done"
            self.cloud._usage_cache = None
        except Exception as e:
            task["state"] = "error"
            task["error"] = (str(e) or "解压失败")[:300]

    def _extract_one_zip(self, zf, info, dest_abs, task):
        rel = info.filename.replace("\\", "/")
        target = os.path.abspath(os.path.join(dest_abs, rel))
        if not (target == dest_abs or target.startswith(dest_abs + os.sep)):
            return
        if info.is_dir() or rel.endswith("/"):
            os.makedirs(target, exist_ok=True)
        else:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src_file, open(target, "wb") as out:
                shutil.copyfileobj(src_file, out, CHUNK)
        task["done"] += 1

    def _extract_one_tar(self, tf, member, dest_abs, task):
        name = member.name.replace("\\", "/")
        target = os.path.abspath(os.path.join(dest_abs, name))
        if not (target == dest_abs or target.startswith(dest_abs + os.sep)):
            return
        if member.isdir():
            os.makedirs(target, exist_ok=True)
        elif member.isfile():
            os.makedirs(os.path.dirname(target), exist_ok=True)
            src_file = tf.extractfile(member)
            if src_file is None:
                return
            with src_file, open(target, "wb") as out:
                shutil.copyfileobj(src_file, out, CHUNK)
        task["done"] += 1

    def _count_files(self, base):
        total = 0
        for _root, _dirs, files in os.walk(base):
            total += len(files)
        return total
