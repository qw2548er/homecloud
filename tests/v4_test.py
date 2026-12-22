#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v4.0 新功能自测：收藏/最近、mkdirs、在线文本与版本历史、全文搜索、重复文件、外观美化包。"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8892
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


def expect_400(path, obj=None):
    try:
        if obj is None:
            jreq(path)
        else:
            jreq(path, obj)
    except urllib.error.HTTPError as e:
        return e.code == 400
    return False


def write(path, content, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(content, bytes):
        with open(path, "wb") as f:
            f.write(content)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)


def main():
    home = tempfile.mkdtemp(prefix="hc-v4-home-")
    root = tempfile.mkdtemp(prefix="hc-v4-root-")
    try:
        write(os.path.join(root, "notes.txt"), "needle original\n")
        write(os.path.join(root, "docs", "readme.md"), "hello fulltext needle-xyz\nsecond line\n")
        write(os.path.join(root, "dup1.txt"), "same-duplicate-content\n")
        write(os.path.join(root, "sub", "dup2.txt"), "same-duplicate-content\n")
        write(os.path.join(root, "bin", "data.bin"), b"\x00\x01\x02binary")
        write(os.path.join(root, "conflict.txt"), "file")
        write(os.path.join(root, "photo.png"), b"\x89PNG\r\n\x1a\n")

        env = dict(os.environ, HOME=home)
        proc = subprocess.Popen(
            [sys.executable, os.path.join(APP_DIR, "server.py"), "--port", str(PORT), "--root", root],
            cwd=APP_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            ready = False
            for _ in range(40):
                try:
                    jreq("/api/ping")
                    ready = True
                    break
                except Exception:
                    time.sleep(0.4)
            check("服务启动", ready)

            # ---- 收藏 / 最近访问 ----
            r = jreq("/api/favorites", {"path": "notes.txt", "action": "add"})
            check("添加收藏", r.get("favorited") is True
                  and any(x["path"] == "notes.txt" for x in r.get("favorites") or []), r)
            items = jreq("/api/favorites")["items"]
            check("收藏列表", any(x["path"] == "notes.txt" and x.get("favorited") for x in items), items)
            r = jreq("/api/favorites", {"path": "notes.txt", "action": "remove"})
            check("取消收藏", r.get("favorited") is False
                  and not any(x["path"] == "notes.txt" for x in jreq("/api/favorites")["items"]), r)
            jreq("/api/favorites", {"path": "notes.txt", "action": "add"})
            jreq("/api/recent", {"path": "notes.txt"})
            jreq("/api/recent", {"path": "docs/readme.md"})
            rec = jreq("/api/recent")["items"]
            check("最近访问顺序", [x["path"] for x in rec[:2]] == ["docs/readme.md", "notes.txt"], rec)
            names = [e["name"] for e in jreq("/api/list?path=")["entries"]]
            check("元数据文件隐藏", ".favorites.json" not in names
                  and ".recent.json" not in names and ".hc-versions" not in names, names)
            check("收藏不存在文件被拒", expect_400("/api/favorites", {"path": "missing.txt", "action": "add"}))

            # ---- mkdirs ----
            r = jreq("/api/mkdirs", {"path": "uploaddir/sub/deep"})
            check("递归建目录", r.get("path") == "uploaddir/sub/deep"
                  and os.path.isdir(os.path.join(root, "uploaddir", "sub", "deep")), r)
            r = jreq("/api/mkdirs", {"path": "uploaddir/sub/deep"})
            check("重复建目录幂等", r.get("ok") is True)
            check("同名文件挡目录", expect_400("/api/mkdirs", {"path": "conflict.txt/x"}))
            check("目录路径穿越被拒", expect_400("/api/mkdirs", {"path": "../outside"}))

            # ---- 在线文本 & 版本历史 ----
            tx = jreq("/api/text?path=" + urllib.parse.quote("notes.txt"))["text"]
            check("读取文本", tx["content"].startswith("needle original"), tx)
            check("读取二进制被拒", expect_400("/api/text?path=" + urllib.parse.quote("bin/data.bin")))
            check("读取非文本类型被拒", expect_400("/api/text?path=" + urllib.parse.quote("photo.png")))
            r = jreq("/api/text", {"path": "notes.txt", "content": "needle edited v2\n"})
            check("保存文本", r.get("ok") is True and r["file"]["size"] == len("needle edited v2\n"), r)
            with open(os.path.join(root, "notes.txt"), encoding="utf-8") as f:
                check("保存写入磁盘", f.read() == "needle edited v2\n")
            vers = jreq("/api/versions?path=" + urllib.parse.quote("notes.txt"))["versions"]
            check("编辑后留下版本", len(vers) == 1 and vers[0]["reason"] == "在线编辑前", vers)
            old_url = (BASE + "/api/version/download?path=" + urllib.parse.quote("notes.txt")
                       + "&id=" + urllib.parse.quote(vers[0]["id"]))
            old_text = urllib.request.urlopen(old_url, timeout=10).read().decode("utf-8")
            check("下载旧版本", old_text == "needle original\n", old_text)
            r = jreq("/api/version/restore", {"path": "notes.txt", "id": vers[0]["id"]})
            check("恢复旧版本", r.get("ok") is True, r)
            with open(os.path.join(root, "notes.txt"), encoding="utf-8") as f:
                check("恢复写入磁盘", f.read() == "needle original\n")
            vers2 = jreq("/api/versions?path=" + urllib.parse.quote("notes.txt"))["versions"]
            check("恢复前也保留版本", len(vers2) == 2, vers2)
            check("非法版本号被拒", expect_400("/api/version/restore", {"path": "notes.txt", "id": "../x"}))
            check("保存非文本被拒", expect_400("/api/text", {"path": "photo.png", "content": "x"}))
            check("新建文本不支持", expect_400("/api/text", {"path": "new.txt", "content": "x"}))

            # ---- 全文搜索 ----
            res = jreq("/api/search?q=" + urllib.parse.quote("fulltext"))["entries"]
            hit = next((e for e in res if e.get("path") == "docs/readme.md"), None)
            check("全文内容搜索", bool(hit and hit.get("match") == "content"
                                     and "fulltext" in (hit.get("snippet") or "")), res)
            res2 = jreq("/api/search?q=" + urllib.parse.quote("notes"))["entries"]
            check("文件名搜索保留", any(e.get("path") == "notes.txt" and e.get("match") == "name"
                                     for e in res2), res2)
            check("内部版本目录不参与搜索",
                  not jreq("/api/search?q=" + urllib.parse.quote("needle"))["entries"]
                  or all(".hc-versions" not in e.get("path", "")
                         for e in jreq("/api/search?q=" + urllib.parse.quote("needle"))["entries"]))

            # ---- 重复文件扫描 ----
            dup = jreq("/api/duplicates")["result"]
            group = next((g for g in dup["groups"]
                          if {f["path"] for f in g["files"]} >= {"dup1.txt", "sub/dup2.txt"}), None)
            check("重复文件扫描", bool(group and group["count"] >= 2 and group["wasted"] > 0), dup)
            check("空元数据不混入重复", all(
                not f["path"].startswith(".") for g in dup["groups"] for f in g["files"]), dup)
            jreq("/api/delete", {"paths": ["sub/dup2.txt"]})
            dup2 = jreq("/api/duplicates")["result"]
            left = next((g for g in dup2["groups"]
                         if {f["path"] for f in g["files"]} >= {"dup1.txt", "sub/dup2.txt"}), None)
            check("重复项删除后组消失", left is None, dup2)

            # ---- 外观 theme / density ----
            app = jreq("/api/appearance")["appearance"]
            check("默认外观字段", app.get("theme") == "default" and app.get("density") == "normal", app)
            r = jreq("/api/appearance", {"color": "#112233", "icon": "heart",
                                          "theme": "dark", "density": "compact"})
            app2 = r.get("appearance") or {}
            check("保存美化包与尺寸", app2.get("theme") == "dark" and app2.get("density") == "compact"
                  and app2.get("color") == "#112233", app2)
            check("非法美化包被拒", expect_400("/api/appearance", {
                "color": "#112233", "icon": "heart", "theme": "nope", "density": "compact"}))
            check("非法尺寸被拒", expect_400("/api/appearance", {
                "color": "#112233", "icon": "heart", "theme": "dark", "density": "huge"}))

            # ---- 鉴权 ----
            jreq("/api/auth/password", {"action": "set", "password": "pw1234"})
            try:
                jreq("/api/favorites")
                check("未登录拒绝收藏接口", False)
            except urllib.error.HTTPError as e:
                check("未登录拒绝收藏接口", e.code in (401, 403), e.code)

            print("\n全部通过（%d 项）" % ok_count)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    finally:
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
