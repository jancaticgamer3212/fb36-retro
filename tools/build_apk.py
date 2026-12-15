#!/usr/bin/env python3
"""Build the patched retro Katana APK.

Steps: substitute __FBHOST__ in the decoded tree, run apktool, restore the
placeholder, zipalign and sign with a v1+v2 key.

Usage:
  python tools/build_apk.py --host 192.168.0.106:8090
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DECODED = os.path.join(ROOT, "work", "decoded")
APKTOOL = os.path.join(HERE, "apktool.jar")
BUILD_DIR = os.path.join(ROOT, "work")
KEYSTORE = os.path.join(HERE, "fb36.keystore")
PASS = "fb36retro"
ALIAS = "fb36"
TOKEN = "__FBHOST__"

FILES = [
    "smali_classes2/com/facebook/config/server/BootstrapPlatformAppHttpConfig.smali",
    "smali_classes2/com/facebook/katana/orca/FbandroidProductionConfig$FbAndroidHttpConfig.smali",
]
SDK = r"C:\Android\Sdk\build-tools\35.0.0"


def run(cmd, **kw):
    print("+", " ".join(cmd) if isinstance(cmd, list) else cmd)
    subprocess.run(cmd, check=True, **kw)


def set_host(decoded, host):
    for rel in FILES:
        path = os.path.join(decoded, rel)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        text = text.replace(TOKEN, host) if TOKEN in text else text.replace(LAST_HOST, host)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)


def restore_token(decoded, host):
    for rel in FILES:
        path = os.path.join(decoded, rel)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text.replace(host, TOKEN))


def ensure_keystore():
    if os.path.isfile(KEYSTORE):
        return
    run([
        "keytool", "-genkeypair", "-keystore", KEYSTORE, "-alias", ALIAS,
        "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
        "-storepass", PASS, "-keypass", PASS,
        "-dname", "CN=Retro FB, OU=fb36, O=fb36, L=, S=, C=US",
    ])


def main():
    global LAST_HOST
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.0.106:8090", help="host:port the app will talk to")
    ap.add_argument("--src", default=DECODED, help="decoded tree to build")
    ap.add_argument("--out", default=os.path.join(ROOT, "fb36-retro.apk"))
    args = ap.parse_args()
    LAST_HOST = args.host
    decoded = os.path.abspath(args.src)

    unsigned = os.path.join(BUILD_DIR, "fb36-unsigned.apk")
    aligned = os.path.join(BUILD_DIR, "fb36-aligned.apk")

    set_host(decoded, args.host)
    try:
        run(["java", "-Xmx2g", "-jar", APKTOOL, "b", decoded, "-o", unsigned])
    finally:
        restore_token(decoded, args.host)

    zipalign = os.path.join(SDK, "zipalign.exe")
    apksigner = os.path.join(SDK, "apksigner.bat")
    run([zipalign, "-f", "-p", "4", unsigned, aligned])
    ensure_keystore()
    run([
        apksigner, "sign", "--ks", KEYSTORE, "--ks-key-alias", ALIAS,
        "--ks-pass", "pass:" + PASS, "--key-pass", "pass:" + PASS,
        "--min-sdk-version", "21", "--v1-signing-enabled", "true",
        "--v2-signing-enabled", "true", "--out", args.out, aligned,
    ])
    run([apksigner, "verify", "--verbose", "--print-certs", args.out])

    h = hashlib.sha256()
    with open(args.out, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    size = os.path.getsize(args.out)
    print(f"\nAPK: {args.out}\nsize: {size:,} bytes\nsha256: {h.hexdigest()}\nhost: {args.host}")


LAST_HOST = ""

if __name__ == "__main__":
    sys.exit(main())
