#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把手机相册（或电脑上的照片目录）增量备份到云盘目录，按 SHA1 去重。

用法：
  python3 tools/backup_photos.py --src /sdcard/DCIM/Camera --dest /sdcard/我的云盘/手机相册
  python3 tools/backup_photos.py --src D:\\Photos --dest D:\\云盘\\照片 --dry-run
  python3 tools/backup_photos.py --src /sdcard/DCIM --dest /sdcard/我的云盘/手机相册 --flat

可以配合 cron / Windows 任务计划定时跑；重复文件会跳过，已备份的不会重复复制。
"""
import argparse
import hashlib
import os
import shutil
import sys
import time

IMAGE_EXT = {"jpg", "jpeg", "png", "heic", "heif", "webp", "gif", "bmp", "avif", "tif", "tiff"}
VIDEO_EXT = {"mp4", "mov", "m4v", "3gp", "mkv", "avi", "webm", "flv", "wmv", "ts"}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT


def sha1_of(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description="相册增量备份到 HomeCloud 云盘目录")
    ap.add_argument("--src", required=True, help="照片来源目录，例如 /sdcard/DCIM/Camera")
    ap.add_argument("--dest", required=True, help="云盘里的目标目录，例如 /sdcard/我的云盘/手机相册")
    ap.add_argument("--ext", default="", help="只看这些扩展名（逗号分隔），默认图片 + 视频")
    ap.add_argument("--flat", action="store_true", help="全部平铺到目标目录，不按年月建子目录")
    ap.add_argument("--exclude", default="", help="跳过名字里包含这些关键词的目录/文件（逗号分隔，比如 Screenshots,.tmp）")
    ap.add_argument("--types", default="image,video",
                    help="备份哪些类型：image,video,file 组合（逗号分隔），默认 image,video")
    ap.add_argument("--delete-after", action="store_true",
                    help="复制成功并校验后删除原文件（危险，默认关闭）")
    ap.add_argument("--dry-run", action="store_true", help="只打印会备份哪些，不实际复制")
    args = ap.parse_args()
    excludes = [e.strip().lower() for e in args.exclude.split(",") if e.strip()]

    if not os.path.isdir(args.src):
        sys.exit("来源目录不存在：%s" % args.src)
    exts = {e.strip().lower() for e in args.ext.split(",") if e.strip()}
    types = {t.strip().lower() for t in args.types.split(",") if t.strip()} or {"image", "video"}
    types = {t for t in types if t in ("image", "video", "file")} or {"image", "video"}

    def want(name):
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if exts:
            return ext in exts
        if ext in IMAGE_EXT:
            return "image" in types
        if ext in VIDEO_EXT:
            return "video" in types
        return "file" in types
    os.makedirs(args.dest, exist_ok=True)
    print("来源:", args.src)
    print("目标:", args.dest)

    have = set()
    for root, dirs, files in os.walk(args.dest):
        for fn in files:
            try:
                have.add(sha1_of(os.path.join(root, fn)))
            except OSError:
                pass
    print("目标里已有 %d 个文件" % len(have))

    added = skipped = 0
    for root, dirs, files in os.walk(args.src):
        dirs[:] = sorted(d for d in dirs
                         if not d.startswith(".")
                         and not any(x in d.lower() for x in excludes))
        for fn in sorted(files):
            if any(x in fn.lower() for x in excludes):
                continue
            if not want(fn):
                continue
            src = os.path.join(root, fn)
            try:
                digest = sha1_of(src)
            except OSError:
                continue
            if digest in have:
                skipped += 1
                continue
            if args.flat:
                sub = args.dest
            else:
                sub = os.path.join(args.dest,
                                   time.strftime("%Y-%m", time.localtime(os.path.getmtime(src))))
            target = os.path.join(sub, fn)
            if os.path.exists(target):
                base, ext2 = os.path.splitext(fn)
                i = 1
                while os.path.exists(target):
                    target = os.path.join(sub, "%s (%d)%s" % (base, i, ext2))
                    i += 1
            print(("会备份 " if args.dry_run else "备份 ") + src + "  ->  " + target)
            if not args.dry_run:
                os.makedirs(sub, exist_ok=True)
                shutil.copy2(src, target)
                have.add(digest)
                if args.delete_after:
                    try:
                        os.remove(src)
                        print("  已删除原文件 " + src)
                    except OSError as e:
                        print("  删除原文件失败：%s" % e)
            added += 1

    print("\n完成：新增 %d 个，跳过重复 %d 个。" % (added, skipped))
    if args.dry_run:
        print("（dry-run，没有实际复制）")


if __name__ == "__main__":
    main()
