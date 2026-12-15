#!/usr/bin/env python3
"""Retarget the decoded tree to a private application id.

The phone ships a Facebook-signed system stub at /system/app/Facebook_stub
with package com.facebook.katana, so an APK using that id can never be
installed (update signatures differ). This rewrites the manifest package and
moves the app's private permissions into its own namespace so both can
coexist.

Usage:
  python tools/rename_package.py work/decoded_retro
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor

NEW_ID = "com.fbretro.katana"

PERMISSIONS = {
    "com.facebook.katana.permission.C2D_MESSAGE":
        "com.fbretro.katana.permission.C2D_MESSAGE",
    "com.facebook.katana.permission.CROSS_PROCESS_BROADCAST_MANAGER":
        "com.fbretro.katana.permission.CROSS_PROCESS_BROADCAST_MANAGER",
    "com.facebook.katana.permission.RECEIVE_ADM_MESSAGE":
        "com.fbretro.katana.permission.RECEIVE_ADM_MESSAGE",
    "com.facebook.katana.provider.ACCESS":
        "com.fbretro.katana.provider.ACCESS",
    "com.facebook.permission.prod.SYSTEM_COMMUNICATION":
        "com.fbretro.permission.prod.SYSTEM_COMMUNICATION",
    "com.facebook.permission.prod.FB_APP_COMMUNICATION":
        "com.fbretro.permission.prod.FB_APP_COMMUNICATION",
    "com.facebook.permission.rti.FBNS_COMMUNICATION_v0":
        "com.fbretro.permission.rti.FBNS_COMMUNICATION_v0",
    "com.facebook.receiver.permission.ACCESS":
        "com.fbretro.receiver.permission.ACCESS",
}

NEEDLE_PKG = b'"com.facebook.katana"'
NEEDLE_PERM = b"com.facebook.permission.prod.FB_APP_COMMUNICATION"


def rewrite_smali(path):
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return 0
    if NEEDLE_PKG not in raw and NEEDLE_PERM not in raw:
        return 0
    src = raw.decode("utf-8", "replace")
    out = src.replace('"com.facebook.katana"', '"%s"' % NEW_ID)
    out = out.replace(
        "com.facebook.permission.prod.FB_APP_COMMUNICATION",
        "com.fbretro.permission.prod.FB_APP_COMMUNICATION",
    )
    if out == src:
        return 0
    try:
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(out)
    except OSError:
        return 0
    return src.count('"com.facebook.katana"')


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.path.join("work", "decoded_retro")
    manifest = os.path.join(root, "AndroidManifest.xml")
    text = open(manifest, encoding="utf-8").read()

    old_attr = 'package="com.facebook.katana"'
    new_attr = 'package="%s"' % NEW_ID
    if old_attr in text:
        assert text.count(old_attr) == 1, "unexpected manifest package attribute"
        text = text.replace(old_attr, new_attr)

    perm_hits = 0
    for old, new in PERMISSIONS.items():
        perm_hits += text.count(old)
        text = text.replace(old, new)
    open(manifest, "w", encoding="utf-8", newline="").write(text)

    paths = []
    for dirpath, _, files in os.walk(root):
        parts = dirpath.replace("\\", "/").split("/")
        if not any(part.startswith("smali") for part in parts):
            continue
        for fn in files:
            if fn.endswith(".smali"):
                paths.append(os.path.join(dirpath, fn))

    workers = min(16, (os.cpu_count() or 4) * 2)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pkg_hits = sum(pool.map(rewrite_smali, paths, chunksize=32))

    print("manifest permissions rewritten:", perm_hits)
    print("smali package literals rewritten:", pkg_hits)
    print("new id:", NEW_ID)


if __name__ == "__main__":
    sys.exit(main())
