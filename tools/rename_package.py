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

    pkg_hits = 0
    for dirpath, _, files in os.walk(root):
        if not any(part.startswith("smali") for part in dirpath.split(os.sep)):
            continue
        for fn in files:
            if not fn.endswith(".smali"):
                continue
            path = os.path.join(dirpath, fn)
            src = open(path, encoding="utf-8", errors="replace").read()
            out = src.replace('"com.facebook.katana"', '"%s"' % NEW_ID)
            out = out.replace(
                "com.facebook.permission.prod.FB_APP_COMMUNICATION",
                "com.fbretro.permission.prod.FB_APP_COMMUNICATION",
            )
            if out != src:
                pkg_hits += src.count('"com.facebook.katana"')
                open(path, "w", encoding="utf-8", newline="").write(out)

    print("manifest permissions rewritten:", perm_hits)
    print("smali package literals rewritten:", pkg_hits)
    print("new id:", NEW_ID)


if __name__ == "__main__":
    sys.exit(main())
