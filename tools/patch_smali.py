#!/usr/bin/env python3
"""Apply the small smali tweaks needed for the retro backend (idempotent).

Usage: patch_smali.py [decoded_dir]

MQTT: MqttConnectionManager.p() is the push connect entry point. The stock
method opens an MQTT/RTI connection to Meta, which made the 2015 client show
"Session Expired" at launch. Stubbing it to return-void disables push.
"""
import os
import re
import sys

DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "work", "decoded_retro")

MQTT_FILE = "smali_classes3/com/facebook/push/mqtt/service/MqttConnectionManager.smali"
MQTT_STUB = """.method private p()V
    .locals 2

    .prologue
    return-void
.end method"""


def patch_mqtt(root):
    path = os.path.join(root, MQTT_FILE)
    if not os.path.isfile(path):
        sys.exit(f"patch_smali: missing {path}")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    pattern = re.compile(r"\.method private p\(\)V\b.*?\.end method", re.S)
    m = pattern.search(text)
    if not m:
        sys.exit(f"patch_smali: method p()V not found in {MQTT_FILE}")
    body = m.group(0)
    if "return-void" in body and len(body) < 160 and "invoke" not in body:
        print("mqtt no-op: already patched")
        return
    text = text[:m.start()] + MQTT_STUB + text[m.end():]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    print("mqtt no-op: patched")


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else DEFAULT
    patch_mqtt(root)


if __name__ == "__main__":
    main()
