#!/usr/bin/env python3
"""Build the Retro Post manager Activity and wire it into the decoded tree.

Usage: build_manager.py [decoded_dir]

Compiles tools/manager/java -> smali (javac -> d8 -> baksmali via apktool.jar),
installs it into smali_classes2/com/fbretro/manager, registers the activity in
AndroidManifest.xml and hooks the floating "Retro" button into
FbMainTabActivity.onResume. Safe to re-run.
"""
import glob
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_DECODED = os.path.join(ROOT, "work", "decoded_retro")
WORK = os.path.join(ROOT, "work", "manager")
SRC_DIR = os.path.join(HERE, "manager", "java", "com", "fbretro", "manager")
DEX_HELPER = os.path.join(HERE, "manager", "DexToSmali.java")
APKTOOL = os.path.join(HERE, "apktool.jar")
MANAGER_SMALI_REL = "smali_classes9/com/fbretro/manager"
APP_REL = "smali/com/facebook/base/app/DelegatingApplication.smali"
OVERLAY_CALL = (
    "    invoke-static {p0}, Lcom/fbretro/manager/RetroOverlay;"
    "->install(Landroid/app/Application;)V"
)


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def sdk_roots():
    roots = []
    for env in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        v = os.environ.get(env)
        if v:
            roots.append(v)
    roots.append(r"C:\Android\Sdk")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(os.path.join(local, "Android", "Sdk"))
    return [r for r in roots if os.path.isdir(r)]


def version_key(name):
    parts = re.findall(r"\d+", name)
    return tuple(int(p) for p in parts) if parts else (0,)


def find_android_jar():
    candidates = []
    for root in sdk_roots():
        candidates += glob.glob(os.path.join(root, "platforms", "android-*", "android.jar"))
    if not candidates:
        sys.exit("Android platform android.jar not found (looked in ANDROID_HOME / C:\\Android\\Sdk / %LOCALAPPDATA%\\Android\\Sdk)")
    candidates.sort(key=lambda p: version_key(os.path.basename(os.path.dirname(p))))
    return candidates[-1]


def find_d8_jar():
    candidates = []
    for root in sdk_roots():
        candidates += glob.glob(os.path.join(root, "build-tools", "*", "lib", "d8.jar"))
    if not candidates:
        sys.exit("d8.jar not found in Android SDK build-tools")
    candidates.sort(key=lambda p: version_key(p.split(os.sep)[-3]))
    return candidates[-1]


def find_jdk():
    candidates = []
    if os.environ.get("JAVA_HOME"):
        candidates.append(os.environ["JAVA_HOME"])
    for pattern in (
        r"C:\Program Files\Eclipse Adoptium\jdk-17*",
        r"C:\Program Files\Java\jdk-17*",
        r"C:\Users\Jan\Android\jdk-17*",
        r"C:\Program Files\Eclipse Adoptium\jdk-*",
        r"C:\Program Files\Java\jdk-*",
        r"C:\Users\Jan\Android\jdk-*",
    ):
        candidates += glob.glob(pattern)
    for home in candidates:
        javac = os.path.join(home, "bin", "javac.exe")
        java = os.path.join(home, "bin", "java.exe")
        if os.path.isfile(javac) and os.path.isfile(java):
            return javac, java
    javac = shutil.which("javac")
    java = shutil.which("java")
    if javac and java:
        return javac, java
    sys.exit("JDK not found: install JDK 17+ or set JAVA_HOME")


def patch_manifest(decoded):
    path = os.path.join(decoded, "AndroidManifest.xml")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if "com.fbretro.manager.RetroManagerActivity" in text:
        print("manifest: manager activity already registered")
        return
    snippet = (
        '        <activity android:exported="false" android:label="Retro Post"'
        ' android:name="com.fbretro.manager.RetroManagerActivity"'
        ' android:theme="@android:style/Theme.Material.Light"'
        ' android:windowSoftInputMode="adjustResize"/>\n'
        '        <activity-alias android:exported="true" android:icon="@drawable/icon_katana"'
        ' android:label="Retro Post" android:name="com.fbretro.manager.RetroPostShortcut"'
        ' android:targetActivity="com.fbretro.manager.RetroManagerActivity">\n'
        '            <intent-filter>\n'
        '                <action android:name="android.intent.action.MAIN"/>\n'
        '                <category android:name="android.intent.category.LAUNCHER"/>\n'
        '            </intent-filter>\n'
        '        </activity-alias>\n'
    )
    m = re.search(
        r'<activity-alias[^>]*android:name="com\.facebook\.katana\.LoginActivity".*?</activity-alias>',
        text, re.S)
    if m:
        text = text[:m.end()] + "\n" + snippet.rstrip("\n") + text[m.end():]
    elif "</application>" in text:
        text = text.replace("</application>", snippet + "    </application>", 1)
    else:
        sys.exit("manifest: could not find insertion point")
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    print("manifest: added RetroManagerActivity + Retro Post launcher shortcut")


def patch_app_hook(decoded):
    """Hook DelegatingApplication.onCreate (classes.dex has method headroom).

    The Retro button itself is attached from an ActivityLifecycleCallbacks
    listener when FbMainTabActivity resumes, so no code in the nearly full
    classes2.dex has to reference the manager classes.
    """
    path = os.path.join(decoded, APP_REL)
    if not os.path.isfile(path):
        sys.exit(f"missing {path}")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if "Lcom/fbretro/manager/RetroOverlay;->install" in text:
        print("overlay hook: already present")
        return
    m = re.search(r"\.method public onCreate\(\)V\b.*?\.end method", text, re.S)
    if not m:
        sys.exit("DelegatingApplication.onCreate not found")
    body = m.group(0)
    if body.count("return-void") != 1:
        sys.exit("DelegatingApplication.onCreate has unexpected return paths")
    new_body = body.replace(
        "    return-void\n.end method",
        "\n" + OVERLAY_CALL + "\n\n    return-void\n.end method",
    )
    text = text[:m.start()] + new_body + text[m.end():]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    print("overlay hook: injected into DelegatingApplication.onCreate")


def main():
    decoded = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DECODED)
    if not os.path.isfile(os.path.join(decoded, "AndroidManifest.xml")):
        sys.exit(f"decoded tree not found: {decoded} (run build_all.py --fresh)")

    javac, java = find_jdk()
    android_jar = find_android_jar()
    d8_jar = find_d8_jar()
    print("jdk:", javac)
    print("android.jar:", android_jar)
    print("d8:", d8_jar)

    classes = os.path.join(WORK, "classes")
    dex = os.path.join(WORK, "dex")
    smali = os.path.join(WORK, "smali")
    tool = os.path.join(WORK, "tool")
    for d in (classes, dex, smali, tool):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)

    sources = sorted(glob.glob(os.path.join(SRC_DIR, "*.java")))
    if not sources:
        sys.exit(f"no manager sources in {SRC_DIR}")
    run([
        javac, "-source", "8", "-target", "8",
        "-bootclasspath", android_jar, "-encoding", "UTF-8",
        "-d", classes,
    ] + sources)

    class_files = []
    for dirpath, _, files in os.walk(classes):
        for fn in files:
            if fn.endswith(".class"):
                class_files.append(os.path.join(dirpath, fn))
    run([
        java, "-cp", d8_jar, "com.android.tools.r8.D8",
        "--min-api", "21", "--lib", android_jar, "--output", dex,
    ] + class_files)

    run([javac, "-cp", APKTOOL, "-d", tool, DEX_HELPER])
    run([
        java, "-cp", tool + os.pathsep + APKTOOL, "DexToSmali",
        os.path.join(dex, "classes.dex"), smali,
    ])

    src_smali = os.path.join(smali, "com", "fbretro", "manager")
    if not os.path.isdir(src_smali):
        sys.exit("baksmali produced no manager smali")
    dest = os.path.join(decoded, *MANAGER_SMALI_REL.split("/"))
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(src_smali, dest)
    print("installed manager smali:", len(os.listdir(dest)), "files ->", MANAGER_SMALI_REL)

    patch_manifest(decoded)
    patch_app_hook(decoded)
    print("build_manager done")


if __name__ == "__main__":
    main()
