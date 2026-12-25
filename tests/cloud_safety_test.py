#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v4.8 维护自测：拍摄时间解析、缩略图（可选）、整盘备份/恢复与回滚。"""

import datetime
import json
import os
import shutil
import struct
import sys
import tempfile
import time
import zipfile

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_HOME = tempfile.mkdtemp(prefix="hc-v48-home-")
os.environ["HOME"] = TEST_HOME
sys.path.insert(0, APP_DIR)
import server as s  # noqa: E402

ok_count = 0


def check(name, cond, detail=""):
    global ok_count
    if not cond:
        raise SystemExit("FAIL: " + name + (" · " + str(detail) if detail else ""))
    ok_count += 1
    print("ok  " + name)


def stamp(dt):
    return int(time.mktime(dt.timetuple()))


def test_shot_time():
    root = tempfile.mkdtemp(prefix="hc-v48-shot-")
    try:
        # filename timestamp must win over the upload/import mtime
        p = os.path.join(root, "shot_20240102030405_12.png")
        with open(p, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        os.utime(p, (time.time() + 99999, time.time() + 99999))
        e = s.entry_of(p, os.path.basename(p), False)
        expect = stamp(datetime.datetime(2024, 1, 2, 3, 4, 5))
        check("filename shot time", e.get("shot_source") == "name" and e.get("shot_at") == expect, e)

        # minimal JPEG with EXIF DateTimeOriginal
        tiff = bytearray()
        tiff += b"II" + struct.pack("<H", 42) + struct.pack("<I", 8)
        tiff += struct.pack("<H", 1)
        tiff += struct.pack("<HHI", 0x8769, 4, 1) + struct.pack("<I", 26)
        tiff += struct.pack("<I", 0)
        tiff += struct.pack("<H", 1)
        tiff += struct.pack("<HHI", 0x9003, 2, 20) + struct.pack("<I", 44)
        tiff += struct.pack("<I", 0)
        tiff += b"2018:07:08 09:10:11\x00"
        jp = os.path.join(root, "exif.jpg")
        with open(jp, "wb") as f:
            f.write(b"\xff\xd8\xff\xe1" + struct.pack(">H", len(tiff) + 8)
                    + b"Exif\x00\x00" + bytes(tiff) + b"\xff\xd9")
        e = s.entry_of(jp, "exif.jpg", False)
        expect = stamp(datetime.datetime(2018, 7, 8, 9, 10, 11))
        check("EXIF DateTimeOriginal", e.get("shot_source") == "exif" and e.get("shot_at") == expect, e)

        plain = os.path.join(root, "plain.png")
        with open(plain, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        e = s.entry_of(plain, "plain.png", False)
        check("unknown shot time stays empty", e.get("shot_at") is None and e.get("shot_source") == "", e)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_thumbnail():
    root = tempfile.mkdtemp(prefix="hc-v48-thumb-")
    try:
        cloud = s.Cloud(root)
        p = os.path.join(root, "pic.png")
        with open(p, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        if s.Image is None:
            check("thumbnail gracefully skips without Pillow", cloud.thumbnail("pic.png", 128) is None)
            return
        from PIL import Image
        Image.new("RGB", (640, 480), (20, 120, 200)).save(p)
        got = cloud.thumbnail("pic.png", 128)
        check("thumbnail generated", bool(got) and got[1] == "image/jpeg")
        from io import BytesIO
        im = Image.open(BytesIO(got[0]))
        check("thumbnail bounded", max(im.size) <= 128, im.size)
        got2 = cloud.thumbnail("pic.png", 128)
        check("thumbnail cached", got2[0] == got[0])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_backup_restore():
    root = tempfile.mkdtemp(prefix="hc-v48-bk-")
    zips = []
    try:
        os.makedirs(os.path.join(root, "相册"))
        os.makedirs(os.path.join(root, ".hc-versions"))
        with open(os.path.join(root, "a.txt"), "w", encoding="utf-8") as f:
            f.write("hello")
        with open(os.path.join(root, "相册", "b.txt"), "w", encoding="utf-8") as f:
            f.write("world")
        with open(os.path.join(root, ".shares.json"), "w", encoding="utf-8") as f:
            f.write("[]")
        with open(os.path.join(root, ".hc-versions", "old.txt"), "w", encoding="utf-8") as f:
            f.write("secret")
        c = s.Cloud(root)
        c.name = "备份云盘"
        zpath, zname, count, total = c.backup_zip()
        zips.append(zpath)
        check("backup count/size", count == 2 and total == 10, (count, total, zname))
        with zipfile.ZipFile(zpath) as z:
            names = set(z.namelist())
        check("backup contains manifest/config/files",
              {"manifest.json", "config.json", "files/a.txt", "files/相册/b.txt"} <= names, names)
        check("backup excludes internal dirs", not any(n.startswith("files/.trash") or n.startswith("files/.hc-versions") for n in names))
        check("backup excludes shares metadata", "files/.shares.json" not in names)

        with open(os.path.join(root, "a.txt"), "w", encoding="utf-8") as f:
            f.write("changed")
        with open(os.path.join(root, "extra.txt"), "w", encoding="utf-8") as f:
            f.write("keep")
        res = c.restore_backup_zip(zpath)
        check("restore overwrote and applied config", res.get("files") == 2 and res.get("config") is True, res)
        with open(os.path.join(root, "a.txt"), encoding="utf-8") as f:
            check("restored content", f.read() == "hello")
        with open(os.path.join(root, "extra.txt"), encoding="utf-8") as f:
            check("extra file preserved", f.read() == "keep")
        check("restored config name", s.load_settings().get("name") == "备份云盘", s.load_settings().get("name"))
    finally:
        for zp in zips:
            try:
                os.remove(zp)
            except OSError:
                pass
        shutil.rmtree(root, ignore_errors=True)


def test_backup_safety():
    root = tempfile.mkdtemp(prefix="hc-v48-safe-")
    try:
        c = s.Cloud(root)
        with open(os.path.join(root, "a.txt"), "w", encoding="utf-8") as f:
            f.write("current")
        os.makedirs(os.path.join(root, "dirconflict"))
        bad = os.path.join(root, "bad.zip")
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("manifest.json", json.dumps({"format": "homecloud-backup", "version": 1}))
            z.writestr("files/../evil.txt", "x")
        try:
            c.restore_backup_zip(bad)
            check("reject path traversal", False)
        except ValueError:
            check("reject path traversal", True)
        rb = os.path.join(root, "rollback.zip")
        with zipfile.ZipFile(rb, "w") as z:
            z.writestr("manifest.json", json.dumps({"format": "homecloud-backup", "version": 1}))
            z.writestr("files/a.txt", "from-backup")
            z.writestr("files/dirconflict", "file-conflict")
        try:
            c.restore_backup_zip(rb)
            check("conflict must fail", False)
        except ValueError:
            check("conflict must fail", True)
        with open(os.path.join(root, "a.txt"), encoding="utf-8") as f:
            check("failed restore rolls back overwritten file", f.read() == "current")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    test_shot_time()
    test_thumbnail()
    test_backup_restore()
    test_backup_safety()
    print("cloud safety tests passed: %d" % ok_count)


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TEST_HOME, ignore_errors=True)
