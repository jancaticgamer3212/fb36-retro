#!/usr/bin/env python3
"""Build the patched retro Katana APK from an already-patched decoded tree.

Steps: substitute __FBHOST__ in the decoded tree, run apktool, restore the
placeholder, zipalign and sign with a v1+v2 key.

Usage:
  python tools/build_apk.py --host 192.168.0.106:8090
  python tools/build_apk.py --host https://myapp.example.com

Normally run through tools/build_all.py (or build.bat), which also decodes and
patches a fresh tree and installs the Retro Post manager activity first.
"""
import argparse
import glob
import hashlib
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DECODED = os.path.join(ROOT, "work", "decoded_retro")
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
MANAGER_DIR = "smali_classes9/com/fbretro/manager"


def run(cmd, **kw):
    print("+", " ".join(cmd) if isinstance(cmd, list) else cmd)
    subprocess.run(cmd, check=True, **kw)


def smali_files(decoded):
    files = list(FILES)
    manager = os.path.join(decoded, *MANAGER_DIR.split("/"))
    if not os.path.isdir(manager):
        sys.exit("manager smali missing: run tools/build_manager.py first")
    for fn in sorted(os.listdir(manager)):
        if fn.endswith(".smali"):
            files.append(MANAGER_DIR + "/" + fn)
    return files


LAST_HOST = ""
LAST_SCHEME = "http"


def parse_target(target):
    t = target.strip().rstrip("/")
    scheme = "http"
    if "://" in t:
        scheme, t = t.split("://", 1)
        scheme = scheme.lower()
    if "/" in t:
        t = t.split("/", 1)[0]
    if scheme not in ("http", "https"):
        sys.exit(f"unsupported scheme {scheme!r} (use http or https)")
    if not t or not re.match(r"^[A-Za-z0-9._-]+(?::\d+)?$", t):
        sys.exit(f"bad host {target!r} (want host[:port] or http(s)://host[:port])")
    return scheme, t


def set_host(decoded, scheme, host):
    global LAST_HOST, LAST_SCHEME
    url = f"{scheme}://{host}"
    for rel in smali_files(decoded):
        path = os.path.join(decoded, *rel.split("/"))
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        if TOKEN in text:
            text = re.sub(r"https?://__FBHOST__", lambda m: url, text)
            text = text.replace(TOKEN, host)
        elif LAST_HOST and LAST_HOST in text:
            text = re.sub(r"https?://" + re.escape(LAST_HOST), lambda m: url, text)
            text = text.replace(LAST_HOST, host)
        elif "http://" in text or "https://" in text:
            text = re.sub(r"https?://[^/\"]+", lambda m: url, text)
        elif rel in FILES:
            sys.exit(f"host placeholder missing in {rel}")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
    LAST_HOST, LAST_SCHEME = host, scheme


def restore_token(decoded, scheme, host):
    url = f"{scheme}://{host}"
    for rel in smali_files(decoded):
        path = os.path.join(decoded, *rel.split("/"))
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        text = text.replace(url, "http://" + TOKEN)
        text = text.replace(host, TOKEN)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)


def version_key(name):
    parts = re.findall(r"\d+", name)
    return tuple(int(p) for p in parts) if parts else (0,)


def find_build_tools():
    roots = []
    for env in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(env):
            roots.append(os.environ[env])
    roots.append(r"C:\Android\Sdk")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(os.path.join(local, "Android", "Sdk"))
    found = []
    for root in roots:
        if os.path.isdir(os.path.join(root, "build-tools")):
            found += glob.glob(os.path.join(root, "build-tools", "*"))
    usable = [d for d in found
              if os.path.isfile(os.path.join(d, "zipalign.exe"))
              and os.path.isfile(os.path.join(d, "apksigner.bat"))]
    if not usable:
        sys.exit("Android SDK build-tools with zipalign/apksigner not found")
    usable.sort(key=lambda p: version_key(os.path.basename(p)))
    return usable[-1]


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
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.0.106:8090",
                    help="host[:port] or http(s)://host[:port] the app will talk to")
    ap.add_argument("--src", default=DECODED, help="decoded tree to build")
    ap.add_argument("--out", default=os.path.join(ROOT, "fb36-retro.apk"))
    args = ap.parse_args()
    scheme, host = parse_target(args.host)
    decoded = os.path.abspath(args.src)
    out = os.path.abspath(args.out)

    unsigned = os.path.join(BUILD_DIR, "fb36-unsigned.apk")
    aligned = os.path.join(BUILD_DIR, "fb36-aligned.apk")
    os.makedirs(BUILD_DIR, exist_ok=True)

    set_host(decoded, scheme, host)
    try:
        # always rebuild dex from smali; the incremental cache can keep a
        # half-written classes*.dex after an interrupted build
        shutil.rmtree(os.path.join(decoded, "build"), ignore_errors=True)
        run(["java", "-Xmx2g", "-jar", APKTOOL, "b", decoded, "-o", unsigned])
    finally:
        restore_token(decoded, scheme, host)

    build_tools = find_build_tools()
    zipalign = os.path.join(build_tools, "zipalign.exe")
    apksigner = os.path.join(build_tools, "apksigner.bat")
    run([zipalign, "-f", "-p", "4", unsigned, aligned])
    ensure_keystore()
    run([
        apksigner, "sign", "--ks", KEYSTORE, "--ks-key-alias", ALIAS,
        "--ks-pass", "pass:" + PASS, "--key-pass", "pass:" + PASS,
        "--min-sdk-version", "21", "--v1-signing-enabled", "true",
        "--v2-signing-enabled", "true", "--out", out, aligned,
    ])
    run([apksigner, "verify", "--verbose", "--print-certs", out])

    h = hashlib.sha256()
    with open(out, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    size = os.path.getsize(out)
    print(f"\nAPK: {out}\nsize: {size:,} bytes\nsha256: {h.hexdigest()}\nhost: {scheme}://{host}")


if __name__ == "__main__":
    sys.exit(main())
