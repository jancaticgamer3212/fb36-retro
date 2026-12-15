#!/usr/bin/env python3
"""One-shot build for fb36-retro.apk.

Usage:
  build.bat                                # auto-detect this PC's LAN IP:8090
  build.bat 192.168.0.106:8090             # LAN host:port
  build.bat shy-bird.playit.gg:12345       # playit.gg TCP tunnel address
  build.bat https://myapp.onrender.com     # hosted HTTPS domain
  build.bat --fresh --apk path\\to\\stock.apk   # re-decode from stock Katana APK

Steps (all idempotent; re-decodes only if the tree is missing or --fresh):
  1. decode stock APK into work/decoded_retro (when needed)
  2. patch API hosts to http://__FBHOST__
  3. rename package to com.fbretro.katana
  4. stub MQTT connect (no "Session Expired" at launch)
  5. compile and install the Retro Post manager activity + overlay button
  6. build, zipalign, sign and verify fb36-retro.apk
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import toolpaths  # noqa: E402

ROOT = os.path.dirname(HERE)
WORK = os.path.join(ROOT, "work")
DECODED = os.path.join(WORK, "decoded_retro")
APKTOOL = os.path.join(HERE, "apktool.jar")
DEFAULT_PORT = 8090


def run(cmd, **kw):
    print("\n+", " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def zip_dir(src, dst):
    if os.path.exists(dst):
        os.remove(dst)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, _, files in os.walk(src):
            for fn in files:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, src).replace(os.sep, "/")
                zf.write(full, rel)


def decode_stock(decoded, apk_arg):
    stock = None
    if apk_arg:
        stock = os.path.abspath(apk_arg)
        if not os.path.isfile(stock):
            sys.exit(f"stock APK not found: {stock}")
    elif os.path.isfile(os.path.join(WORK, "stock.apk")):
        stock = os.path.join(WORK, "stock.apk")
    elif os.path.isdir(os.path.join(ROOT, "apk")):
        stock = os.path.join(WORK, "stock.apk")
        print("repacking stock files from apk/ ->", stock)
        zip_dir(os.path.join(ROOT, "apk"), stock)
    else:
        sys.exit("fresh decode needs --apk path\\to\\stock-katana.apk")
    if os.path.isdir(decoded):
        shutil.rmtree(decoded)
    run([toolpaths.java_cmd(), "-Xmx2g", "-jar", APKTOOL, "d", stock, "-o", decoded, "-f"])
    sanitize_resources(decoded)


BOGUS_INTERNAL = re.compile(
    r'\s+internal:(?:singleLineTitle|fontProviderCerts)="\d+(?:\.\d+)?dip?"'
)


def sanitize_resources(decoded):
    # apktool's bundled framework mis-maps private framework attrs 0x0101055c/5d
    # to singleLineTitle/fontProviderCerts; aapt2 rejects the bogus values.
    fixed = 0
    for dirpath, _, files in os.walk(os.path.join(decoded, "res")):
        for fn in files:
            if not fn.endswith(".xml"):
                continue
            p = os.path.join(dirpath, fn)
            with open(p, encoding="utf-8") as fh:
                text = fh.read()
            new = BOGUS_INTERNAL.sub("", text)
            if new != text:
                with open(p, "w", encoding="utf-8", newline="") as fh:
                    fh.write(new)
                fixed += 1
    if fixed:
        print(f"sanitized {fixed} resource XML(s)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("host_pos", nargs="?",
                    help="host[:port] or http(s)://host[:port] (default: this PC's LAN IP:8090)")
    ap.add_argument("--host", default="")
    ap.add_argument("--apk", default="", help="stock Katana APK for --fresh decode")
    ap.add_argument("--fresh", action="store_true", help="re-decode from stock APK")
    ap.add_argument("--src", default=DECODED)
    ap.add_argument("--out", default=os.path.join(ROOT, "fb36-retro.apk"))
    args = ap.parse_args()

    host = args.host_pos or args.host or f"{toolpaths.lan_ip()}:{DEFAULT_PORT}"
    print("== target server:", host, "==")
    decoded = os.path.abspath(args.src)
    os.makedirs(WORK, exist_ok=True)

    if args.fresh or not os.path.isfile(os.path.join(decoded, "AndroidManifest.xml")):
        print("== decoding stock APK ==")
        decode_stock(decoded, args.apk)

    print("== patching hosts ==")
    run([sys.executable, os.path.join(HERE, "patch_hosts.py"), decoded])

    manifest = os.path.join(decoded, "AndroidManifest.xml")
    with open(manifest, encoding="utf-8") as fh:
        mtext = fh.read()
    if 'package="com.fbretro.katana"' in mtext:
        print("== package rename: already done ==")
    else:
        print("== renaming package ==")
        run([sys.executable, os.path.join(HERE, "rename_package.py"), decoded])

    print("== patching smali ==")
    run([sys.executable, os.path.join(HERE, "patch_smali.py"), decoded])

    print("== building Retro Post manager activity ==")
    run([sys.executable, os.path.join(HERE, "build_manager.py"), decoded])

    print("== building APK ==")
    run([sys.executable, os.path.join(HERE, "build_apk.py"),
         "--host", host, "--src", decoded, "--out", os.path.abspath(args.out)])


if __name__ == "__main__":
    main()
