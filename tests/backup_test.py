#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""备份引擎自测（零依赖，CI 可跑）：python3 tests/backup_test.py"""

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import backup  # noqa: E402

FAILED = []


def check(name, ok, detail=""):
    if ok:
        print("ok  " + name)
    else:
        print("FAIL " + name + (" · " + str(detail) if detail else ""))
        FAILED.append(name)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def main():
    tmp = tempfile.mkdtemp(prefix="hc-backup-")
    try:
        root = os.path.join(tmp, "cloud")
        os.makedirs(root)
        photos = os.path.join(tmp, "src", "DCIM")
        docs = os.path.join(tmp, "src", "Documents")
        apk_dir = os.path.join(tmp, "src", "APK")
        data_dir = os.path.join(tmp, "src", "导出")

        write(os.path.join(photos, "Camera", "p1.jpg"), "photo-one")
        write(os.path.join(photos, "Camera", "p2.mp4"), "video-two")
        write(os.path.join(photos, "Screenshots", "shot.png"), "shot")
        write(os.path.join(photos, "Camera", "deep", "a", "b", "deep.jpg"), "deep")
        write(os.path.join(docs, "note.txt"), "note")
        write(os.path.join(docs, "archive.zip"), "zipdata")
        write(os.path.join(apk_dir, "app.apk"), "apkdata")
        write(os.path.join(data_dir, "contacts.vcf"), "BEGIN:VCARD")
        write(os.path.join(data_dir, "sms_backup.xml"), "<sms/>")
        write(os.path.join(data_dir, "random_config.txt"), "not contacts")

        sources = [
            {"id": "photos", "label": "照片", "paths": photos, "types": ["image", "video"], "max_depth": 0, "enabled": True},
            {"id": "docs", "label": "文档", "paths": docs, "types": ["file"], "max_depth": 0, "enabled": True},
            {"id": "apk", "label": "安装包", "paths": apk_dir, "types": ["apk"], "max_depth": 2, "enabled": True},
        ]
        data_sources = [{"id": "data", "label": "联系人导出", "paths": data_dir, "max_depth": 1, "enabled": True}]

        r1 = backup.run_backup(root, "测试手机", sources, data_sources, exclude="Screenshots")
        check("第一次备份成功", r1.get("ok") and r1["files"] == 6, r1)
        check("第一次全部为复制", r1["copied"] == 6 and r1["linked"] == 0, r1)
        check("数据文件计入", r1["data"] == 2, r1)
        m1 = backup.load_manifest(root, "测试手机", r1["snapshot"])
        check("排除 Screenshots", not any("Screenshots" in (f.get("rel") or "") for f in m1["files"]))

        # 第二次：新增一张图 + 复制一份同名内容
        write(os.path.join(photos, "Camera", "p3.jpg"), "photo-three")
        write(os.path.join(photos, "Camera", "p1-copy.jpg"), "photo-one")
        r2 = backup.run_backup(root, "测试手机", sources, data_sources, exclude="Screenshots")
        check("第二次备份成功", r2.get("ok"), r2)
        check("第二次只复制新增文件", r2["copied"] == 1, r2)
        check("重复内容按块链接（不重复占空间）", r2["linked"] == 7, r2)

        snaps = backup.list_snapshots(root, "测试手机")
        check("快照列表 2 个", len(snaps) == 2, snaps)
        check("快照大小字段", all(s["stored_bytes"] >= 0 for s in snaps), snaps)

        # 恢复到临时目录
        dest = os.path.join(tmp, "restore")
        rr = backup.restore_snapshot(root, "测试手机", snaps[-1]["id"], dest)
        check("恢复成功", rr["ok"] and rr["restored"] == 8, rr)
        check("恢复内容正确", open(os.path.join(dest, "photos", "Camera", "p1.jpg"), "rb").read() == b"photo-one")
        check("恢复数据文件", os.path.isfile(os.path.join(dest, "data", "contacts.vcf")))
        check("恢复短信导出", os.path.isfile(os.path.join(dest, "data", "sms_backup.xml")))
        check("无关 txt 不收录", not os.path.exists(os.path.join(dest, "data", "random_config.txt")))

        # 删除快照
        backup.delete_snapshot(root, "测试手机", r2["snapshot"])
        check("删除后只剩 1 个快照", len(backup.list_snapshots(root, "测试手机")) == 1)

        # 保留策略：再跑一次并 keep=1
        r3 = backup.run_backup(root, "测试手机", sources, data_sources, exclude="Screenshots", keep=1)
        snaps3 = backup.list_snapshots(root, "测试手机")
        check("保留策略只留 1 个", len(snaps3) == 1, snaps3)

        # 深度限制：max_depth=1 时 deep 文件不备份
        r4 = backup.run_backup(root, "测试手机", [
            {"id": "photos", "label": "照片", "paths": photos, "types": ["image"], "max_depth": 1, "enabled": True},
        ], [], snapshot_id="20260101_000000")
        m4 = backup.load_manifest(root, "测试手机", r4["snapshot"])
        check("深度限制生效", r4["files"] == 4 and not any("deep" in f["rel"] for f in m4["files"]), r4)

        # 索引文件存在且能复用
        idx = backup.load_index(root, "测试手机")
        check("索引有内容", len(idx["files"]) > 0 and len(idx["keys"]) > 0, len(idx["files"]))
        print("\n备份引擎全部自测完成")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILED:
        print("失败项：%s" % ", ".join(FAILED))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
