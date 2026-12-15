#!/usr/bin/env python3
"""Patch API base hosts in the decoded Katana tree to a placeholder host.

Usage: patch_hosts.py [decoded_dir]
Replaces the API bootstrap hosts and the production URL template with
http://__FBHOST__/... so build_apk.py can substitute a real host at build time.
Safe to run more than once: already-patched strings are left alone.
"""
import os
import re
import sys

DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "work", "decoded_retro")

EDITS = {
    "smali_classes2/com/facebook/config/server/BootstrapPlatformAppHttpConfig.smali": [
        ("https://b-api.facebook.com", "http://__FBHOST__/b-api"),
        ("https://b-graph.facebook.com", "http://__FBHOST__/b-graph"),
    ],
    "smali_classes2/com/facebook/katana/orca/FbandroidProductionConfig$FbAndroidHttpConfig.smali": [
        ('const-string v1, "https://"', 'const-string v1, "http://__FBHOST__/"'),
        ('const-string v1, ".%s"', 'const-string v1, ""'),
        ('const-string v0, "http://h.%s"', 'const-string v0, "http://__FBHOST__/h"'),
    ],
}


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else DEFAULT
    for rel, pairs in EDITS.items():
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            sys.exit(f"missing file: {path}")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for old, new in pairs:
            if old in text:
                text = text.replace(old, new)
            elif new in text:
                pass
            elif re.search(re.escape(new).replace("__FBHOST__", r'[^"/]+'), text):
                pass  # already patched with a concrete host
            else:
                sys.exit(f"patch_hosts: neither original nor patched form found in {rel}: {old}")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        print("hosts patched:", rel)
    print("done")


if __name__ == "__main__":
    main()
