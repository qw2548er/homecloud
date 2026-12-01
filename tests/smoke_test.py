#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HomeCloud 冒烟测试：只用标准库打接口，本地 / CI 都能跑。

用法：python tests/smoke_test.py [http://127.0.0.1:8899]
"""
import json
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

    jreq("/api/delete", {"paths": [name]})
    jreq("/api/trash/empty", {})

    # 系统设置 / 开机自启
    info = jreq("/api/system")["system"]
    check("system info", bool(info.get("version")) and "tunnel" in info and "autostart" in info)
    check("masked addresses", all("ip_display" in a for a in info.get("addresses", [])))
    auto = jreq("/api/system/autostart", {"enabled": True})["autostart"]
    check("autostart enable", auto.get("hook_installed") is True)
    auto = jreq("/api/system/autostart", {"enabled": False})["autostart"]
    check("autostart disable", auto.get("hook_installed") is False)

    print("\n全部通过（%d 项）" % ok_count)


if __name__ == "__main__":
    main()
