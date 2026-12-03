#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HomeCloud 手机备份引擎（零依赖，只用标准库）。

把手机里的照片、视频、文档、安装包、联系人/短信导出文件备份到云盘，
按「设备名/时间」生成快照，内容按 SHA1 去重（第二次起只备份新文件）。

目录结构：
  <云盘根>/备份/<设备名>/<快照ID>/
      files/<来源id>/<相对路径>     # 文件内容
      data/<文件名>                 # 联系人/短信导出文件
      manifest.json                 # 这次备份的清单
  <云盘根>/备份/<设备名>/_index.json  # 内容去重索引 + 文件指纹缓存

命令行用法：
  python3 tools/backup.py run --root /sdcard/我的云盘 --device 我的手机 \
      --source "photos|照片/视频|/sdcard/DCIM|image,video|0" \
      --source "docs|文档/录音|/sdcard/Documents;/sdcard/Music|file|4" \
      --source "apk|安装包|/sdcard/Download;/sdcard/Documents|apk|2" \
      --data "data|联系人/短信导出|/sdcard/Download;/sdcard/Documents|1" \
      --exclude "Screenshots,.thumbnails,.trashed,.nomedia" --keep 0
  python3 tools/backup.py list --root ... --device ...
  python3 tools/backup.py restore --root ... --device ... --snapshot 20261203_215000 --dest /sdcard/恢复_xxx
  python3 tools/backup.py delete --root ... --device ... --snapshot 20261203_215000

服务端也可以 import 本模块直接调用 run_backup() / list_snapshots() / restore_snapshot()。
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time

BACKUP_DIR_NAME = "备份"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".bmp", ".avif", ".jfif"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".3gp", ".webm", ".m4v", ".ts"}
APK_EXT = {".apk", ".apks", ".xapk"}
DATA_EXT = {".vcf", ".xml", ".csv"}
DATA_NAME_EXT = {".json", ".txt"}
DATA_KEYWORDS = ("contact", "contacts", "通讯录", "联系人", "sms", "短信", "calllog", "call_log", "通话")
SKIP_DIRS = {".thumbnails", ".trashed", ".android", ".tmfs", ".nomedia", "cache", ".cache"}
CHUNK = 1024 * 1024
INDEX_NAME = "_index.json"


class BackupError(Exception):
    pass


def now_ts():
    return int(time.time())


def safe_name(name):
    name = str(name or "").strip() or "我的手机"
    return re.sub(r'[\\/:*?"<>|]', "_", name)[:80]


def backup_base(root, device):
    return os.path.join(root, BACKUP_DIR_NAME, safe_name(device))


def snapshot_dir(root, device, snapshot_id):
    return os.path.join(backup_base(root, device), str(snapshot_id))


def index_path(root, device):
    return os.path.join(backup_base(root, device), INDEX_NAME)


def load_index(root, device):
    path = index_path(root, device)
    data = {"version": 1, "files": {}, "keys": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            data["files"] = raw.get("files") if isinstance(raw.get("files"), dict) else {}
            data["keys"] = raw.get("keys") if isinstance(raw.get("keys"), dict) else {}
    except Exception:
        pass
    return data


def save_index(root, device, index):
    base = backup_base(root, device)
    os.makedirs(base, exist_ok=True)
    path = index_path(root, device)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False)
    os.replace(tmp, path)


def file_sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _ext(name):
    return os.path.splitext(name)[1].lower()


def _type_of(name):
    ext = _ext(name)
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in APK_EXT:
        return "apk"
    return "file"


def _excluded(rel, exclude_list):
    low = rel.lower()
    for word in exclude_list:
        if word and word.lower() in low:
            return True
    return False


def _iter_source_files(base, max_depth):
    """遍历来源目录，产出 (相对路径, 绝对路径, 深度)。max_depth<=0 表示不限。"""
    base = os.path.abspath(base)
    if not os.path.isdir(base):
        return
    root_depth = base.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        depth = dirpath.rstrip(os.sep).count(os.sep) - root_depth
        if max_depth and depth >= max_depth:
            dirnames[:] = []
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            abs_p = os.path.join(dirpath, name)
            rel = os.path.relpath(abs_p, base)
            yield rel, abs_p, depth


def _scan_sources(sources, exclude_list):
    """扫描所有来源，返回待备份文件列表。"""
    picked = []
    seen_hash_keys = set()
    for src in sources:
        if not src.get("enabled", True):
            continue
        sid = src.get("id") or "src"
        types = set(src.get("types") or ["image", "video"])
        max_depth = int(src.get("max_depth") or 0)
        for base in [p.strip() for p in str(src.get("paths") or "").split(";") if p.strip()]:
            for rel, abs_p, depth in _iter_source_files(base, max_depth):
                rel = rel.replace("\\", "/")
                if _excluded(rel, exclude_list):
                    continue
                kind = _type_of(rel)
                if kind not in types:
                    continue
                try:
                    st = os.stat(abs_p)
                except OSError:
                    continue
                if not os.path.isfile(abs_p):
                    continue
                picked.append({
                    "source": sid,
                    "rel": "files/%s/%s" % (sid, rel),
                    "abs": abs_p,
                    "size": st.st_size,
                    "mtime": int(st.st_mtime),
                    "key": "%s|%s|%d|%d" % (sid, rel, st.st_size, int(st.st_mtime)),
                })
                seen_hash_keys.add(picked[-1]["key"])
    return picked


def _scan_data_sources(data_sources, exclude_list):
    picked = []
    for src in data_sources:
        if not src.get("enabled", True):
            continue
        max_depth = int(src.get("max_depth") or 2)
        for base in [p.strip() for p in str(src.get("paths") or "").split(";") if p.strip()]:
            for rel, abs_p, depth in _iter_source_files(base, max_depth):
                rel = rel.replace("\\", "/")
                if _excluded(rel, exclude_list):
                    continue
                ext = _ext(rel)
                if ext in DATA_EXT:
                    pass
                elif ext in DATA_NAME_EXT and any(k in rel.lower() for k in DATA_KEYWORDS):
                    pass
                else:
                    continue
                try:
                    st = os.stat(abs_p)
                except OSError:
                    continue
                if not os.path.isfile(abs_p):
                    continue
                flat = rel.replace("/", "_")
                picked.append({
                    "source": src.get("id") or "data",
                    "rel": "data/%s" % flat,
                    "abs": abs_p,
                    "size": st.st_size,
                    "mtime": int(st.st_mtime),
                    "key": "%s|%s|%d|%d" % (src.get("id") or "data", rel, st.st_size, int(st.st_mtime)),
                })
    return picked


def _write_manifest(base, manifest):
    path = os.path.join(base, "manifest.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def run_backup(root, device, sources, data_sources=None, exclude="", keep=0, snapshot_id=None):
    """执行一次备份，返回摘要 dict。"""
    started = now_ts()
    exclude_list = [w.strip() for w in str(exclude or "").split(",") if w.strip()]
    device = safe_name(device)
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise BackupError("云盘目录不存在：%s" % root)
    base = backup_base(root, device)
    os.makedirs(base, exist_ok=True)
    sid = snapshot_id or time.strftime("%Y%m%d_%H%M%S")
    if not snapshot_id:
        n = 1
        while os.path.isdir(os.path.join(base, sid)):
            n += 1
            sid = time.strftime("%Y%m%d_%H%M%S") + "_%d" % n
    snap = os.path.join(base, sid)
    os.makedirs(snap, exist_ok=True)
    index = load_index(root, device)
    files_map = index.setdefault("files", {})
    keys_map = index.setdefault("keys", {})

    plan = _scan_sources(sources or [], exclude_list)
    data_plan = _scan_data_sources(data_sources or [], exclude_list)

    stats = {"files": 0, "copied": 0, "linked": 0, "bytes": 0,
             "data": 0, "errors": len(plan) - len(plan) if False else 0}
    errors = []
    added_files = []
    added_data = []

    for item in plan:
        st = {"size": item["size"], "mtime": item["mtime"]}
        sha1 = keys_map.get(item["key"])
        if not sha1:
            try:
                sha1 = file_sha1(item["abs"])
            except OSError as e:
                errors.append("%s: %s" % (item["rel"], e))
                continue
            keys_map[item["key"]] = sha1
        dest_abs = os.path.join(snap, item["rel"])
        stored = False
        prev = files_map.get(sha1)
        if prev and os.path.isfile(os.path.join(backup_base(root, device), prev["snapshot"], prev["path"])):
            stored = False
        else:
            try:
                os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
                shutil.copy2(item["abs"], dest_abs)
                stored = True
                files_map[sha1] = {"snapshot": sid, "path": item["rel"]}
                stats["copied"] += 1
                stats["bytes"] += item["size"]
            except OSError as e:
                errors.append("%s: %s" % (item["rel"], e))
                continue
        if not stored:
            stats["linked"] += 1
        stats["files"] += 1
        added_files.append({"rel": item["rel"], "source": item["source"], "size": st["size"],
                            "mtime": st["mtime"], "sha1": sha1, "stored": stored})

    for item in data_plan:
        sha1 = keys_map.get(item["key"])
        if not sha1:
            try:
                sha1 = file_sha1(item["abs"])
            except OSError as e:
                errors.append("%s: %s" % (item["rel"], e))
                continue
            keys_map[item["key"]] = sha1
        dest_abs = os.path.join(snap, item["rel"])
        try:
            os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
            shutil.copy2(item["abs"], dest_abs)
            stats["data"] += 1
        except OSError as e:
            errors.append("%s: %s" % (item["rel"], e))
            continue
        added_data.append({"rel": item["rel"], "source": item["source"], "size": item["size"],
                           "mtime": item["mtime"], "sha1": sha1, "stored": True})

    finished = now_ts()
    manifest = {
        "version": 2,
        "device": device,
        "snapshot": sid,
        "started_at": started,
        "finished_at": finished,
        "sources": sources or [],
        "data_sources": data_sources or [],
        "exclude": str(exclude or ""),
        "stats": {
            "files": stats["files"],
            "copied": stats["copied"],
            "linked": stats["linked"],
            "bytes": stats["bytes"],
            "data": stats["data"],
            "errors": len(errors),
        },
        "errors": errors[:50],
        "files": added_files,
        "data": added_data,
    }
    _write_manifest(snap, manifest)
    save_index(root, device, index)

    if keep:
        _prune(root, device, int(keep))

    return {
        "ok": True,
        "device": device,
        "snapshot": sid,
        "started_at": started,
        "finished_at": finished,
        "duration_ms": int((finished - started) * 1000),
        "files": stats["files"],
        "copied": stats["copied"],
        "linked": stats["linked"],
        "bytes": stats["bytes"],
        "data": stats["data"],
        "errors": errors[:10],
    }


def _prune(root, device, keep):
    snaps = list_snapshots(root, device)
    if keep <= 0 or len(snaps) <= keep:
        return []
    removed = []
    index = load_index(root, device)
    files_map = index.get("files") or {}
    for snap in snaps[:-keep]:
        sid = snap["id"]
        try:
            shutil.rmtree(snapshot_dir(root, device, sid))
        except OSError:
            continue
        removed.append(sid)
        for sha1, entry in list(files_map.items()):
            if entry.get("snapshot") == sid:
                files_map.pop(sha1, None)
    save_index(root, device, index)
    return removed


def list_snapshots(root, device):
    base = backup_base(root, device)
    out = []
    try:
        names = sorted(os.listdir(base), reverse=True)
    except OSError:
        return out
    for name in names:
        if name == INDEX_NAME or not re.match(r"^\d{8}_\d{6}(_\d+)?$", name):
            continue
        snap = os.path.join(base, name)
        manifest_path = os.path.join(snap, "manifest.json")
        item = {"id": name, "files": 0, "copied": 0, "linked": 0, "bytes": 0,
                "data": 0, "finished_at": 0, "errors": 0}
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                m = json.load(f)
            st = m.get("stats") or {}
            item["content_bytes"] = sum(int(f.get("size") or 0) for f in (m.get("files") or [])) \
                + sum(int(f.get("size") or 0) for f in (m.get("data") or []))
            item.update({
                "files": int(st.get("files") or 0),
                "copied": int(st.get("copied") or 0),
                "linked": int(st.get("linked") or 0),
                "bytes": int(st.get("bytes") or 0),
                "data": int(st.get("data") or 0),
                "finished_at": int(m.get("finished_at") or 0),
                "errors": int(st.get("errors") or 0),
            })
        except Exception:
            pass
        size_bytes = 0
        for dirpath, _dirnames, filenames in os.walk(snap):
            for fn in filenames:
                if fn == "manifest.json":
                    continue
                try:
                    size_bytes += os.path.getsize(os.path.join(dirpath, fn))
                except OSError:
                    pass
        item["stored_bytes"] = size_bytes
        out.append(item)
    return out


def load_manifest(root, device, snapshot_id):
    path = os.path.join(snapshot_dir(root, device, snapshot_id), "manifest.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def snapshot_entries(root, device, snapshot_id):
    """返回快照的逻辑文件列表（不含目录），rel 已去掉 files/ 前缀。"""
    manifest = load_manifest(root, device, snapshot_id)
    out = []
    for entry in list(manifest.get("files") or []) + list(manifest.get("data") or []):
        rel = entry.get("rel") or ""
        if rel.startswith("files/"):
            rel = rel[len("files/"):]
        elif not rel.startswith("data/"):
            rel = rel.lstrip("/")
        out.append({"rel": rel, "size": entry.get("size") or 0,
                    "mtime": entry.get("mtime") or 0, "sha1": entry.get("sha1") or ""})
    return out


def browse_snapshot(root, device, snapshot_id, prefix=""):
    """按目录浏览快照（秒传的文件也能看到），返回当前层的目录和文件。"""
    manifest = load_manifest(root, device, snapshot_id)
    prefix = str(prefix or "").strip().strip("/")
    dir_counts = {}
    files = []
    for entry in snapshot_entries(root, device, snapshot_id):
        rel = entry["rel"]
        if prefix:
            if not rel.startswith(prefix + "/"):
                continue
            rel = rel[len(prefix) + 1:]
        if "/" in rel:
            head = rel.split("/", 1)[0]
            dir_counts[head] = dir_counts.get(head, 0) + 1
        else:
            files.append({"name": rel, "size": entry["size"], "mtime": entry["mtime"],
                          "rel": (prefix + "/" if prefix else "") + rel})
    entries = [{"name": name, "is_dir": True, "count": dir_counts[name]}
               for name in sorted(dir_counts)]
    files.sort(key=lambda x: x["name"])
    for f in files:
        f["is_dir"] = False
    entries += files
    return {"device": device, "snapshot": snapshot_id, "path": prefix,
            "entries": entries, "stats": manifest.get("stats") or {},
            "total": len(snapshot_entries(root, device, snapshot_id))}


def resolve_entry(root, device, snapshot_id, rel):
    """把逻辑 rel 解析成实际存在的文件路径（可能是别的快照里的秒传文件）。"""
    manifest = load_manifest(root, device, snapshot_id)
    rel = str(rel or "").strip().lstrip("/")
    want = {"files/" + rel, "data/" + rel, rel}
    for entry in list(manifest.get("files") or []) + list(manifest.get("data") or []):
        if entry.get("rel") not in want:
            continue
        if entry.get("stored"):
            path = os.path.join(snapshot_dir(root, device, snapshot_id), entry["rel"])
            if os.path.isfile(path):
                return path
        sha1 = entry.get("sha1") or ""
        if sha1:
            index = load_index(root, device)
            prev = (index.get("files") or {}).get(sha1)
            if prev:
                path = os.path.join(backup_base(root, device), prev["snapshot"], prev["path"])
                if os.path.isfile(path):
                    return path
    return ""


def delete_snapshot(root, device, snapshot_id):
    snap = snapshot_dir(root, device, snapshot_id)
    if not os.path.isdir(snap):
        raise BackupError("备份不存在")
    shutil.rmtree(snap)
    index = load_index(root, device)
    files_map = index.get("files") or {}
    for sha1, entry in list(files_map.items()):
        if entry.get("snapshot") == snapshot_id:
            files_map.pop(sha1, None)
    save_index(root, device, index)
    return True


def resolve_source_file(root, device, manifest, sha1):
    """根据 sha1 找到实际文件（可能在别的快照里）"""
    for entry in manifest.get("files") or []:
        if entry.get("sha1") == sha1:
            if entry.get("stored"):
                return os.path.join(snapshot_dir(root, device, manifest["snapshot"]), entry["rel"])
    index = load_index(root, device)
    prev = (index.get("files") or {}).get(sha1)
    if prev:
        return os.path.join(backup_base(root, device), prev["snapshot"], prev["path"])
    return ""


def restore_snapshot(root, device, snapshot_id, dest, only=None):
    manifest = load_manifest(root, device, snapshot_id)
    dest = os.path.abspath(dest)
    os.makedirs(dest, exist_ok=True)
    copied = 0
    bytes_ = 0
    errors = []
    entries = list(manifest.get("files") or []) + list(manifest.get("data") or [])
    for entry in entries:
        rel = entry.get("rel") or ""
        if only and not any(rel == x or rel.startswith(x.rstrip("/") + "/") for x in only):
            continue
        src = ""
        if entry.get("stored"):
            src = os.path.join(snapshot_dir(root, device, snapshot_id), rel)
        elif entry.get("sha1"):
            src = resolve_source_file(root, device, manifest, entry["sha1"])
        if not src or not os.path.isfile(src):
            errors.append("找不到内容：%s" % rel)
            continue
        target = os.path.join(dest, rel[len("files/"):] if rel.startswith("files/") else rel)
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(src, target)
            copied += 1
            bytes_ += entry.get("size") or 0
        except OSError as e:
            errors.append("%s: %s" % (rel, e))
    return {"ok": True, "restored": copied, "bytes": bytes_, "dest": dest, "errors": errors[:10]}


def parse_sources(args):
    out = []
    for raw in args or []:
        parts = str(raw).split("|")
        while len(parts) < 5:
            parts.append("")
        sid, label, paths, types, depth = parts[:5]
        out.append({
            "id": sid.strip() or "src",
            "label": label.strip() or sid.strip() or "来源",
            "paths": paths.strip(),
            "types": [t.strip() for t in types.split(",") if t.strip()] or ["image", "video"],
            "max_depth": int(depth.strip() or 0),
            "enabled": True,
        })
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="HomeCloud 手机备份")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_common(p):
        p.add_argument("--root", required=True)
        p.add_argument("--device", default="我的手机")

    p_run = sub.add_parser("run")
    add_common(p_run)
    p_run.add_argument("--source", action="append", default=[])
    p_run.add_argument("--data", action="append", default=[])
    p_run.add_argument("--exclude", default="")
    p_run.add_argument("--keep", type=int, default=0)

    p_list = sub.add_parser("list")
    add_common(p_list)

    p_restore = sub.add_parser("restore")
    add_common(p_restore)
    p_restore.add_argument("--snapshot", required=True)
    p_restore.add_argument("--dest", required=True)

    p_del = sub.add_parser("delete")
    add_common(p_del)
    p_del.add_argument("--snapshot", required=True)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "run":
            result = run_backup(args.root, args.device, parse_sources(args.source),
                                parse_sources(args.data), args.exclude, args.keep)
        elif args.cmd == "list":
            result = {"ok": True, "device": args.device, "snapshots": list_snapshots(args.root, args.device)}
        elif args.cmd == "restore":
            result = restore_snapshot(args.root, args.device, args.snapshot, args.dest)
        else:
            result = {"ok": delete_snapshot(args.root, args.device, args.snapshot)}
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
