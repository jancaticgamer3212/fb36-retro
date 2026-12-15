"""Locate a JDK and Android SDK tools from standard env vars and OS paths."""
import glob
import os
import re
import shutil
import sys


def version_key(name):
    parts = re.findall(r"\d+", name)
    return tuple(int(p) for p in parts) if parts else (0,)


def sdk_roots():
    roots = []
    for env in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        v = os.environ.get(env)
        if v:
            roots.append(v)
    adb = shutil.which("adb")
    if adb:
        adb_dir = os.path.dirname(os.path.abspath(adb))
        sdk = os.path.dirname(adb_dir)
        if (os.path.basename(adb_dir).lower() == "platform-tools"
                and (os.path.isdir(os.path.join(sdk, "platforms"))
                     or os.path.isdir(os.path.join(sdk, "build-tools")))):
            roots.append(sdk)
    home = os.path.expanduser("~")
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        roots.append(os.path.join(local, "Android", "Sdk"))
        roots.append(r"C:\Android\Sdk")
    elif sys.platform == "darwin":
        roots.append(os.path.join(home, "Library", "Android", "sdk"))
    else:
        roots.append(os.path.join(home, "Android", "Sdk"))
        roots.append("/opt/android-sdk")
        roots.append("/usr/lib/android-sdk")
    out = []
    for root in roots:
        root = os.path.abspath(os.path.expandvars(os.path.expanduser(root)))
        if os.path.isdir(root) and root not in out:
            out.append(root)
    return out


def find_android_jar():
    candidates = []
    for root in sdk_roots():
        candidates += glob.glob(os.path.join(root, "platforms", "android-*", "android.jar"))
    if not candidates:
        sys.exit("Android platform android.jar not found: set ANDROID_HOME/ANDROID_SDK_ROOT "
                 "or install an Android SDK platform")
    candidates.sort(key=lambda p: version_key(os.path.basename(os.path.dirname(p))))
    return candidates[-1]


def find_d8_jar():
    candidates = []
    for root in sdk_roots():
        candidates += glob.glob(os.path.join(root, "build-tools", "*", "lib", "d8.jar"))
    if not candidates:
        sys.exit("d8.jar not found in Android SDK build-tools: set ANDROID_HOME/ANDROID_SDK_ROOT "
                 "or install build-tools")
    candidates.sort(key=lambda p: version_key(p.split(os.sep)[-3]))
    return candidates[-1]


def find_build_tools():
    exe = ".exe" if os.name == "nt" else ""
    signer = "apksigner.bat" if os.name == "nt" else "apksigner"
    candidates = []
    for root in sdk_roots():
        candidates += glob.glob(os.path.join(root, "build-tools", "*"))
    usable = [d for d in candidates
              if os.path.isfile(os.path.join(d, "zipalign" + exe))
              and os.path.isfile(os.path.join(d, signer))]
    if not usable:
        sys.exit("Android SDK build-tools with zipalign/apksigner not found: "
                 "set ANDROID_HOME/ANDROID_SDK_ROOT or install build-tools")
    usable.sort(key=lambda p: version_key(os.path.basename(p)))
    return usable[-1]


def _jdk_candidates():
    candidates = []
    if os.environ.get("JAVA_HOME"):
        candidates.append(os.environ["JAVA_HOME"])
    home = os.path.expanduser("~")
    if os.name == "nt":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        patterns = [
            os.path.join(pf, "Eclipse Adoptium", "jdk-*"),
            os.path.join(pf, "Eclipse Foundation", "jdk-*"),
            os.path.join(pf, "Java", "jdk-*"),
            os.path.join(pf, "Microsoft", "jdk-*"),
            os.path.join(pf, "Zulu", "zulu-*"),
            os.path.join(pf, "BellSoft", "LibericaJDK-*"),
            os.path.join(pf, "Android", "Android Studio", "jbr"),
            os.path.join(local, "Programs", "Android Studio", "jbr"),
            os.path.join(local, "Android", "jbr"),
            os.path.join(home, ".jdks", "*"),
        ]
    elif sys.platform == "darwin":
        patterns = [
            "/Library/Java/JavaVirtualMachines/*/Contents/Home",
            "/Applications/Android Studio.app/Contents/jbr/Contents/Home",
            os.path.join(home, "Library", "Java", "JavaVirtualMachines", "*", "Contents", "Home"),
        ]
    else:
        patterns = [
            "/usr/lib/jvm/*",
            "/opt/android-studio/jbr",
            os.path.join(home, "android-studio", "jbr"),
            os.path.join(home, ".jdks", "*"),
        ]
    for pattern in patterns:
        candidates += glob.glob(pattern)
    return candidates


def _jdk_bin(name):
    exe = (".exe" if os.name == "nt" else "")
    for home in _jdk_candidates():
        path = os.path.join(home, "bin", name + exe)
        if os.path.isfile(path):
            return path
    return shutil.which(name)


def find_jdk():
    javac = _jdk_bin("javac")
    java = _jdk_bin("java")
    if javac and java:
        return javac, java
    sys.exit("JDK not found: install JDK 17+ or set JAVA_HOME")


def java_cmd():
    java = _jdk_bin("java")
    if not java:
        sys.exit("java not found: install JDK 17+ or set JAVA_HOME")
    return java


def keytool_cmd():
    return _jdk_bin("keytool") or "keytool"


def lan_ip():
    """Best-effort primary LAN IPv4 address of this PC (no packets are sent)."""
    import socket
    candidates = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            candidates.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        candidates += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    for ip in candidates:
        if ip and not ip.startswith(("127.", "169.254.", "0.")):
            return ip
    return "127.0.0.1"
