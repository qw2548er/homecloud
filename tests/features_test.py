#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文件整理能力自测：移动 / 复制 / 重名编号 / 路径限制 / PDF 内联 / 回收站自动清理。"""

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
PORT = 8898
BASE = "http://127.0.0.1:%d" % PORT
ok_count = 0


def check(name, cond, detail=""):
    global ok_count
    if not cond:
        raise SystemExit("FAIL: " + name + (" · " + str(detail) if detail else ""))
    ok_count += 1
    print("ok  " + name)


def jreq(path, obj=None, headers=None, timeout=15):
    body = json.dumps(obj).encode() if obj is not None else None
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(BASE + path, data=body,
                                 method="POST" if body is not None else "GET", headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def list_names(path):
    return [e["name"] for e in jreq("/api/list?path=" + urllib.parse.quote(path))["entries"]]


def expect_400(path, obj):
    try:
        jreq(path, obj)
    except urllib.error.HTTPError as e:
        return e.code == 400
    return False


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def main():
    home = tempfile.mkdtemp(prefix="hc-feat-home-")
    root = tempfile.mkdtemp(prefix="hc-feat-root-")
    try:
        os.makedirs(os.path.join(root, "alpha", "sub"), exist_ok=True)
        os.makedirs(os.path.join(root, "dest"), exist_ok=True)
        os.makedirs(os.path.join(root, "dest2"), exist_ok=True)
        write(os.path.join(root, "rootfile.txt"), "hello")
        write(os.path.join(root, "alpha", "a.txt"), "a")
        write(os.path.join(root, "alpha", "sub", "b.txt"), "b")
        with open(os.path.join(root, "pic.pdf"), "wb") as f:
            f.write(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n")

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

            # 复制文件
            r = jreq("/api/transfer", {"paths": ["rootfile.txt"], "dest": "dest", "mode": "copy"})
            check("复制文件", r.get("ok") is True and r.get("count") == 1, r)
            check("复制后原件仍在", os.path.exists(os.path.join(root, "rootfile.txt"))
                  and "rootfile.txt" in list_names("dest"))
            jreq("/api/transfer", {"paths": ["rootfile.txt"], "dest": "dest", "mode": "copy"})
            check("重名自动编号", "rootfile (1).txt" in list_names("dest"), list_names("dest"))

            # 复制文件夹
            r = jreq("/api/transfer", {"paths": ["alpha"], "dest": "dest", "mode": "copy"})
            check("复制文件夹", r.get("count") == 1
                  and os.path.exists(os.path.join(root, "dest", "alpha", "sub", "b.txt")), r)

            # 移动文件（和副本重名，自动再编号）
            r = jreq("/api/transfer", {"paths": ["rootfile.txt"], "dest": "dest", "mode": "move"})
            check("移动文件", r.get("count") == 1
                  and not os.path.exists(os.path.join(root, "rootfile.txt")), r)
            check("移动冲突编号", "rootfile (2).txt" in list_names("dest"), list_names("dest"))

            # 移动到当前目录 = 跳过
            r = jreq("/api/transfer", {"paths": ["alpha"], "dest": "", "mode": "move"})
            check("同目录移动跳过", r.get("count") == 0, r)

            # 目标在自身内部 / 自身 / 路径穿越 / 空选择 / 目标不存在
            check("拒绝复制到自身内部",
                  expect_400("/api/transfer", {"paths": ["alpha"], "dest": "alpha/sub", "mode": "copy"}))
            check("拒绝移动到自身",
                  expect_400("/api/transfer", {"paths": ["alpha"], "dest": "alpha", "mode": "move"}))
            check("拒绝路径穿越",
                  expect_400("/api/transfer", {"paths": ["pic.pdf"], "dest": "../escape", "mode": "copy"}))
            check("拒绝空选择",
                  expect_400("/api/transfer", {"paths": [], "dest": "dest", "mode": "copy"}))
            check("目标不存在被拒",
                  expect_400("/api/transfer", {"paths": ["pic.pdf"], "dest": "nope", "mode": "copy"}))

            # 同时选中父文件夹和子项，只处理父文件夹
            r = jreq("/api/transfer", {"paths": ["alpha", "alpha/sub/b.txt"], "dest": "dest2", "mode": "copy"})
            check("嵌套选择只处理父文件夹", r.get("count") == 1
                  and os.path.exists(os.path.join(root, "dest2", "alpha", "sub", "b.txt")), r)

            # PDF 内联响应（给前端 pdf 预览用）
            req = urllib.request.Request(BASE + "/file?path=pic.pdf")
            with urllib.request.urlopen(req, timeout=10) as resp:
                ctype = resp.headers.get("Content-Type", "")
                cdisp = resp.headers.get("Content-Disposition", "")
                body = resp.read()
            check("PDF 内联预览响应", "pdf" in ctype.lower() and cdisp.lower().startswith("inline")
                  and body.startswith(b"%PDF"), (ctype, cdisp))

            # 回收站自动清理
            write(os.path.join(root, "trashme.txt"), "old")
            jreq("/api/delete", {"paths": ["trashme.txt"]})
            trash = jreq("/api/trash")["items"]
            check("删除进回收站", len(trash) == 1 and trash[0]["name"] == "trashme.txt", trash)
            meta_p = os.path.join(root, ".trash", trash[0]["id"], "meta.json")
            with open(meta_p, "r", encoding="utf-8") as f:
                meta = json.load(f)
            meta["deleted_at"] = int(time.time()) - 10 * 86400
            with open(meta_p, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False)
            r = jreq("/api/system/trash", {"days": 7})
            check("保存回收站保留天数", r.get("trash_days") == 7 and r.get("ok") is True, r)
            gone = False
            for _ in range(25):
                time.sleep(0.2)
                if not jreq("/api/trash")["items"]:
                    gone = True
                    break
            check("过期回收站条目被清理", gone, jreq("/api/trash")["items"])

            write(os.path.join(root, "keepme.txt"), "new")
            jreq("/api/delete", {"paths": ["keepme.txt"]})
            jreq("/api/system/trash", {"days": 7})
            time.sleep(0.8)
            items = jreq("/api/trash")["items"]
            check("未过期条目保留", any(x["name"] == "keepme.txt" for x in items), items)
            check("系统状态含保留天数", jreq("/api/system")["system"].get("trash_days") == 7)
            jreq("/api/system/trash", {"days": 0})
            check("关闭自动清理", jreq("/api/system")["system"].get("trash_days") == 0)
            check("保留天数越界被拒", expect_400("/api/system/trash", {"days": 99999}))

            # 鉴权：设置密码后未登录不能做文件操作
            jreq("/api/auth/password", {"action": "set", "password": "pw1234"})
            try:
                jreq("/api/transfer", {"paths": ["pic.pdf"], "dest": "dest", "mode": "copy"})
                check("未登录拒绝文件操作", False)
            except urllib.error.HTTPError as e:
                check("未登录拒绝文件操作", e.code in (401, 403), e.code)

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
