#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HomeCloud 冒烟测试：只用标准库打接口，本地 / CI 都能跑。

用法：python tests/smoke_test.py [http://127.0.0.1:8899]
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8899").rstrip("/")
ok_count = 0


def check(name, cond):
    global ok_count
    if not cond:
        raise SystemExit("FAIL: " + name)
    ok_count += 1
    print("ok  " + name)


def req(path, data=None, method=None, headers=None):
    r = urllib.request.Request(
        BASE + path, data=data,
        method=method or ("POST" if data is not None else "GET"),
        headers=headers or {})
    with urllib.request.urlopen(r, timeout=15) as resp:
        return resp.status, resp.read()


def jreq(path, obj=None, headers=None):
    body = json.dumps(obj).encode() if obj is not None else None
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    st, raw = req(path, body, headers=h)
    return json.loads(raw)


def main():
    for _ in range(40):
        try:
            p = jreq("/api/ping")
            break
        except Exception:
            time.sleep(0.5)
    else:
        raise SystemExit("FAIL: 服务没起来 " + BASE)
    check("ping", p.get("ok") is True)
    jreq("/api/system/name", {"name": "冒烟云盘"})
    check("rename cloud", jreq("/api/ping").get("name") == "冒烟云盘")
    jreq("/api/system/name", {"name": "我的云盘"})
    check("rename cloud back", jreq("/api/ping").get("name") == "我的云盘")

    root = jreq("/api/list?path=")
    check("list root", root.get("ok") is True and isinstance(root.get("entries"), list))

    name = "冒烟测试-" + str(int(time.time()))
    jreq("/api/mkdir", {"path": "", "name": name})
    payload = b"hello homecloud\n" * 10
    st, raw = req("/api/upload?path=" + urllib.parse.quote(name), payload,
                  headers={"X-File-Name": urllib.parse.quote("hello.txt")})
    check("upload", json.loads(raw).get("ok") is True)

    st, raw = req("/download?path=" + urllib.parse.quote(name + "/hello.txt"))
    check("download", raw == payload)
    ds = jreq("/api/dirsize?path=" + urllib.parse.quote(name))
    check("dir size", int(ds.get("size") or 0) >= len(payload))

    # 批量删除（界面「全部删除」用同一接口）
    jreq("/api/mkdir", {"path": "", "name": "批量删除测试"})
    for fn in ("a.txt", "b.txt"):
        req("/api/upload?path=" + urllib.parse.quote("批量删除测试"), b"x",
            headers={"X-File-Name": urllib.parse.quote(fn)})
    jreq("/api/delete", {"paths": ["批量删除测试/a.txt", "批量删除测试/b.txt"]})
    left = [e["name"] for e in jreq("/api/list?path=" + urllib.parse.quote("批量删除测试"))["entries"]]
    check("batch delete", "a.txt" not in left and "b.txt" not in left)
    jreq("/api/delete", {"paths": ["批量删除测试"]})
    jreq("/api/trash/empty", {})

    # 分片上传（断点续传）
    part = b"chunked upload test " * 100
    total_bytes = len(part)
    hdrs = {"X-File-Name": urllib.parse.quote("chunked.txt"), "X-Upload-Total": str(total_bytes)}
    uid = "a" * 32
    st, raw = req("/api/upload/chunk?path=" + urllib.parse.quote(name) +
                  "&upload=" + uid + "&offset=0", part[:120], headers=hdrs)
    j1 = json.loads(raw)
    check("chunk upload part1", j1.get("ok") is True and j1.get("done") is False)
    st, raw = req("/api/upload/chunk?path=" + urllib.parse.quote(name) +
                  "&upload=" + uid + "&offset=120", part[120:], headers=hdrs)
    j2 = json.loads(raw)
    check("chunk upload part2", j2.get("ok") is True and j2.get("done") is True)
    st, raw = req("/download?path=" + urllib.parse.quote(name + "/chunked.txt"))
    check("chunk upload content", raw == part)

    st, raw = req("/zip?path=" + urllib.parse.quote(name))
    check("zip folder", raw[:2] == b"PK")

    s = jreq("/api/search?q=" + urllib.parse.quote("hello"))
    check("search", any(e.get("name") == "hello.txt" for e in s.get("entries", [])))

    sh = jreq("/api/share", {"path": name + "/hello.txt", "hours": 24})
    token = sh["share"]["token"]
    check("share create", bool(token) and sh["share"]["url"] == "/s/" + token)
    st, raw = req("/s/" + token)
    check("share page", "hello.txt" in raw.decode("utf-8", "ignore"))
    st, raw = req("/s/" + token + "/download")
    check("share download", raw == payload)
    shares = jreq("/api/shares")
    check("share list", any(x["token"] == token for x in shares.get("shares", [])))
    check("share delete", jreq("/api/share/delete", {"token": token}).get("ok") is True)
    st, raw = req("/s/" + token)
    check("share revoked", "分享不可用" in raw.decode("utf-8", "ignore"))

    jreq("/api/delete", {"paths": [name + "/hello.txt"]})
    tr = jreq("/api/trash")["items"]
    tid = [t["id"] for t in tr if t.get("orig") == name + "/hello.txt"][0]
    jreq("/api/trash/restore", {"ids": [tid]})
    st, raw = req("/download?path=" + urllib.parse.quote(name + "/hello.txt"))
    check("trash restore", raw == payload)

    # 回收站批量恢复（界面「恢复选中」用同一接口）
    for fn in ("batch-a.txt", "batch-b.txt"):
        req("/api/upload?path=" + urllib.parse.quote(name), b"x",
            headers={"X-File-Name": urllib.parse.quote(fn)})
    jreq("/api/delete", {"paths": [name + "/batch-a.txt", name + "/batch-b.txt"]})
    tr = jreq("/api/trash")["items"]
    ids = [t["id"] for t in tr
           if t.get("orig") in (name + "/batch-a.txt", name + "/batch-b.txt")]
    check("trash batch ids", len(ids) == 2)
    jreq("/api/trash/restore", {"ids": ids})
    back = [e["name"] for e in jreq("/api/list?path=" + urllib.parse.quote(name))["entries"]]
    check("trash batch restore", "batch-a.txt" in back and "batch-b.txt" in back)

    jreq("/api/delete", {"paths": [name]})
    jreq("/api/trash/empty", {})

    # 系统设置 / 开机自启
    info = jreq("/api/system")["system"]
    check("system info", bool(info.get("version")) and "tunnel" in info and "autostart" in info)
    r = jreq("/api/system/root", {"root": info.get("root")})
    check("storage root", r.get("ok") is True and r.get("root") == info.get("root"))
    check("masked addresses", all("ip_display" in a for a in info.get("addresses", [])))
    auto = jreq("/api/system/autostart", {"enabled": True})["autostart"]
    check("autostart enable", auto.get("hook_installed") is True)
    auto = jreq("/api/system/autostart", {"enabled": False})["autostart"]
    check("autostart disable", auto.get("hook_installed") is False)

    # WebDAV
    st, raw = req("/webdav", method="OPTIONS")
    check("webdav options", st == 200)
    st, raw = req("/webdav/", method="PROPFIND", headers={"Depth": "0"})
    check("webdav propfind root", st == 207 and b"multistatus" in raw)
    check("webdav mkcol", req("/webdav/davtest", method="MKCOL")[0] == 201)
    dav_body = b"dav hello"
    st, raw = req("/webdav/davtest/a.txt", data=dav_body, method="PUT",
                  headers={"Content-Type": "application/octet-stream"})
    check("webdav put", st in (201, 204))
    check("webdav get", req("/webdav/davtest/a.txt")[1] == dav_body)
    st, raw = req("/webdav/davtest", method="PROPFIND", headers={"Depth": "1"})
    check("webdav propfind listing", b"a.txt" in raw)
    st, raw = req("/webdav/davtest/a.txt", method="MOVE",
                  headers={"Destination": "/webdav/davtest/b.txt", "Overwrite": "T"})
    check("webdav move", st in (201, 204))
    check("webdav delete", req("/webdav/davtest", method="DELETE")[0] == 204)

    # 头像
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    st, raw = req("/api/avatar", png, headers={"Content-Type": "image/png"})
    j = json.loads(raw)
    check("avatar upload", j.get("ok") is True and j.get("avatar", "").startswith("/avatar/"))
    st, raw = req("/avatar/admin")
    check("avatar serve", st == 200 and raw == png)
    check("me avatar", jreq("/api/me")["me"].get("has_avatar") is True)
    jreq("/api/avatar", {"action": "remove"})
    check("avatar remove", jreq("/api/me")["me"].get("has_avatar") is False)

    # 外观（主题色 / 图标）
    check("appearance get", (jreq("/api/appearance").get("appearance") or {}).get("color") == "#2563eb")
    j = jreq("/api/appearance", {"color": "#10b981", "icon": "heart"})
    check("appearance set", (j.get("appearance") or {}).get("color") == "#10b981")
    st, raw = req("/app-icon.svg")
    check("app icon svg", st == 200 and b"#10b981" in raw)
    jreq("/api/appearance", {"color": "#2563eb", "icon": "cloud"})

    # 访问密码开关
    j = jreq("/api/auth/password", {"action": "set", "password": "test1234"})
    check("password set", j.get("auth", {}).get("enabled") is True)
    try:
        req("/api/list?path=")
        check("password required", False)
    except urllib.error.HTTPError as e:
        check("password required", e.code == 401)
    login_req = urllib.request.Request(
        BASE + "/api/login", data=json.dumps({"password": "test1234"}).encode(), method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(login_req, timeout=10) as r:
        cookie = r.headers.get("Set-Cookie") or ""
    token = cookie.split("hc_auth=")[1].split(";")[0] if "hc_auth=" in cookie else ""
    check("password login", bool(token))
    auth_headers = {"Cookie": "hc_auth=" + token}
    st, raw = req("/api/list?path=", headers=auth_headers)
    check("password session", st == 200)
    j = jreq("/api/auth/password", {"action": "remove"}, headers=auth_headers)
    check("password remove", j.get("auth", {}).get("enabled") is False)
    check("password removed", req("/api/list?path=")[0] == 200)

    # 多用户
    check("me endpoint", "me" in jreq("/api/me"))
    jreq("/api/auth/password", {"action": "set", "password": "admin1234"})
    add_req = urllib.request.Request(
        BASE + "/api/login", data=json.dumps({"username": "", "password": "admin1234"}).encode(),
        method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(add_req, timeout=10) as r:
        admin_cookie = (r.headers.get("Set-Cookie") or "").split("hc_auth=")[1].split(";")[0]
    admin_headers = {"Cookie": "hc_auth=" + admin_cookie,
                     "Content-Type": "application/json"}
    u = jreq("/api/users", {"action": "add", "name": "bob", "password": "bob1234",
                            "root": "bobdir", "readonly": False}, headers=admin_headers)
    check("user add", u.get("user", {}).get("name") == "bob")
    bob_login = urllib.request.Request(
        BASE + "/api/login", data=json.dumps({"username": "bob", "password": "bob1234"}).encode(),
        method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(bob_login, timeout=10) as r:
        bob_cookie = (r.headers.get("Set-Cookie") or "").split("hc_auth=")[1].split(";")[0]
    jreq("/api/users", {"action": "update", "name": "bob", "new_name": "bob2",
                        "password": "bob5678", "readonly": True}, headers=admin_headers)
    names = [x["name"] for x in jreq("/api/users", headers=admin_headers)["users"]]
    check("user update", "bob2" in names and "bob" not in names)
    bob_login = urllib.request.Request(
        BASE + "/api/login", data=json.dumps({"username": "bob2", "password": "bob5678"}).encode(),
        method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(bob_login, timeout=10) as r:
        bob_cookie = (r.headers.get("Set-Cookie") or "").split("hc_auth=")[1].split(";")[0]
    bob_headers = {"Cookie": "hc_auth=" + bob_cookie}
    check("user login", req("/api/list?path=", headers=bob_headers)[0] == 200)
    try:
        req("/api/upload?path=", b"x",
            headers={"Cookie": "hc_auth=" + bob_cookie,
                     "X-File-Name": urllib.parse.quote("ro.txt")})
        check("readonly blocked", False)
    except urllib.error.HTTPError as e:
        check("readonly blocked", e.code == 403)
    try:
        req("/api/system", headers=bob_headers)
        check("user forbidden system", False)
    except urllib.error.HTTPError as e:
        check("user forbidden system", e.code == 403)
    jreq("/api/users", {"action": "delete", "name": "bob2"}, headers=admin_headers)
    jreq("/api/delete", {"paths": ["bobdir"]}, headers=admin_headers)
    jreq("/api/trash/empty", {}, headers=admin_headers)
    check("user delete", all(x["name"] not in ("bob", "bob2")
                             for x in jreq("/api/users", headers=admin_headers)["users"]))
    jreq("/api/auth/password", {"action": "remove"},
         headers={"Cookie": "hc_auth=" + admin_cookie, "Content-Type": "application/json"})

    # 相册自动备份
    photo = jreq("/api/photo")["photo"]
    check("photo status", "enabled" in photo and "src" in photo)
    jreq("/api/photo", {"action": "save", "src": "/tmp/definitely-not-exist",
                        "dest": "photo-test", "interval_minutes": 30, "exclude": "Screenshots"})
    check("photo exclude", jreq("/api/photo")["photo"].get("exclude") == "Screenshots")
    jreq("/api/photo", {"action": "save", "types": ["image"], "delete_after": True})
    ph = jreq("/api/photo")["photo"]
    check("photo types", ph.get("types") == ["image"])
    check("photo delete_after", ph.get("delete_after") is True)
    jreq("/api/photo", {"action": "save", "types": ["image", "video"], "delete_after": False})
    jreq("/api/photo", {"action": "run"})
    result = ""
    for _ in range(20):
        time.sleep(0.5)
        result = (jreq("/api/photo")["photo"] or {}).get("last_result") or ""
        if result:
            break
    check("photo run", "不存在" in result or "失败" in result)
    check("photo history", len(jreq("/api/photo")["photo"].get("history") or []) >= 1)
    jreq("/api/photo", {"action": "disable"})
    check("photo disable", jreq("/api/photo")["photo"]["enabled"] is False)

    # 离线下载（直链，从自己服务器拉一个静态文件）
    off = jreq("/api/tasks/offline", {"action": "add", "url": BASE + "/static/icon.svg",
                                      "dest": "offline-test", "mode": "http"})["task"]
    state = ""
    for _ in range(40):
        time.sleep(0.5)
        cur = [t for t in jreq("/api/tasks")["tasks"]["offline"] if t["id"] == off["id"]][0]
        state = cur["state"]
        if state in ("done", "error"):
            break
    check("offline download", state == "done")
    check("offline saved", any(e["name"].endswith(".svg")
                               for e in jreq("/api/list?path=offline-test")["entries"]))
    jreq("/api/delete", {"paths": ["offline-test"]})
    jreq("/api/trash/empty", {})

    # 分享提取码 + 下载次数上限
    st, raw = req("/api/upload?path=", b"share password body",
                  headers={"X-File-Name": urllib.parse.quote("pwshare.txt")})
    check("share source upload", json.loads(raw).get("ok") is True)
    share = jreq("/api/share", {"path": "pwshare.txt", "hours": 1,
                                "password": "2468", "max_downloads": 1})["share"]
    share_token = share["token"]
    page = req("/s/" + share_token)[1].decode("utf-8", "ignore")
    check("share password page", "请输入提取码" in page)
    try:
        jreq("/s/" + share_token + "/unlock", {"password": "bad"})
        check("share wrong password", False)
    except urllib.error.HTTPError as e:
        check("share wrong password", e.code == 403)
    unlock = urllib.request.Request(
        BASE + "/s/" + share_token + "/unlock",
        data=json.dumps({"password": "2468"}).encode(), method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(unlock, timeout=10) as r:
        share_cookie = (r.headers.get("Set-Cookie") or "").split(";")[0]
    check("share unlock", "share_" in share_cookie)
    share_headers = {"Cookie": share_cookie}
    page = req("/s/" + share_token, headers=share_headers)[1].decode("utf-8", "ignore")
    check("share unlocked page", "请输入提取码" not in page)
    st, raw = req("/s/" + share_token + "/download", headers=share_headers)
    check("share download", raw == b"share password body")
    try:
        req("/s/" + share_token + "/download", headers=share_headers)
        check("share download limit", False)
    except urllib.error.HTTPError as e:
        check("share download limit", e.code == 403)
    stats = jreq("/api/share/stats?token=" + share_token).get("stats", {})
    check("share stats views", int(stats.get("views") or 0) >= 1)
    check("share stats downloads", int(stats.get("downloads") or 0) >= 1)
    check("share stats daily", len(stats.get("daily") or []) == 14)
    st, raw = req("/api/share/stats/export?token=" + share_token)
    check("share export csv", st == 200 and "日期,访问,下载" in raw.decode("utf-8-sig", "ignore"))
    jreq("/api/share/delete", {"token": share_token})
    jreq("/api/delete", {"paths": ["pwshare.txt"]})
    jreq("/api/trash/empty", {})

    # 安全：登录限流 / 安全日志 / https cookie（都在后台，不在页面显示）
    jreq("/api/auth/password", {"action": "set", "password": "limit1234"})
    sec_login = urllib.request.Request(
        BASE + "/api/login", data=json.dumps({"username": "", "password": "limit1234"}).encode(),
        method="POST", headers={"Content-Type": "application/json", "X-Forwarded-Proto": "https"})
    with urllib.request.urlopen(sec_login, timeout=10) as r:
        sec_cookie = r.headers.get("Set-Cookie") or ""
    check("secure cookie", "Secure" in sec_cookie)
    try:
        req("/api/system")
    except urllib.error.HTTPError:
        pass
    for _ in range(5):
        try:
            jreq("/api/login", {"username": "", "password": "wrong"})
        except urllib.error.HTTPError:
            pass
    try:
        jreq("/api/login", {"username": "", "password": "wrong"})
        check("login rate limit", False)
    except urllib.error.HTTPError as e:
        check("login rate limit", e.code == 429)
    token = ""
    try:
        conf = json.load(open(os.path.expanduser("~/.homecloud/settings.json"), encoding="utf-8"))
        token = (conf.get("auth") or {}).get("local_token") or ""
    except Exception:
        pass
    log = jreq("/api/security/log", headers={"X-HC-Local": token}).get("events", [])
    kinds = [x.get("kind") for x in log]
    check("security log", "login_fail" in kinds and "unauthorized" in kinds)
    jreq("/api/auth/password", {"action": "remove"}, headers={"X-HC-Local": token})
    check("security cleanup", req("/api/list?path=")[0] == 200)

    # 手机备份接口（引擎行为由 tests/backup_test.py 覆盖）
    bk = jreq("/api/backup").get("backup", {})
    check("backup status", bool(bk.get("device")) and isinstance(bk.get("sources"), list))
    check("backup snapshots", isinstance(bk.get("snapshots"), list))

    # 停止服务接口（放在最后：调用后服务会退出）
    st, raw = req("/api/system/stop", b"{}", headers={"Content-Type": "application/json"})
    check("server stop", st == 200 and b"stopped" in raw)

    print("\n全部通过（%d 项）" % ok_count)


if __name__ == "__main__":
    main()
