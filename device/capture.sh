#!/usr/bin/env bash
# Capture Facebook 36 behaviour on a USB-connected device.
# Usage: ./capture.sh [output.log]
set -u

ADB="${ADB:-adb}"
OUT="${1:-fb36-session.log}"
PKG="com.facebook.katana"

"$ADB" wait-for-device >/dev/null
echo "device: $("$ADB" shell getprop ro.build.version.release | tr -d '\r') (API $("$ADB" shell getprop ro.build.version.sdk | tr -d '\r'))"
"$ADB" shell am force-stop "$PKG"
"$ADB" logcat -c
echo "recording to $OUT - open the app and reproduce the failure, Ctrl-C to stop"
"$ADB" logcat -v threadtime | tee "$OUT" |
  grep -iE "ssl|cert|trust|katana|facebook|graphql|auth\.login|okhttp|liger|fatal|exception" --line-buffered
