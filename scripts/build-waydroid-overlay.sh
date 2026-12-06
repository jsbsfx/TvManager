#!/bin/sh
# Сборка оверлея deploy/waydroid/nostatusbar → deploy/waydroid/HomeTvNoStatusBar.apk.
# Нужны: aapt, apksigner (apt), framework-res.apk из запущенного Waydroid (берётся сам).
# Подпись — одноразовый ключ: для предустановленного статического оверлея годится любой.
set -eu
REPO=$(cd "$(dirname "$0")/.." && pwd)
SRC="$REPO/deploy/waydroid/nostatusbar"
OUT="$REPO/deploy/waydroid/HomeTvNoStatusBar.apk"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
sudo waydroid shell -- cat /system/framework/framework-res.apk > "$T/framework-res.apk"
aapt package -f -M "$SRC/AndroidManifest.xml" -S "$SRC/res" -I "$T/framework-res.apk" -F "$T/unsigned.apk"
keytool -genkeypair -keystore "$T/k.jks" -storepass hometv -keypass hometv -alias o \
    -keyalg RSA -keysize 2048 -validity 36500 -dname "CN=Home TV overlay" >/dev/null 2>&1
apksigner sign --ks "$T/k.jks" --ks-pass pass:hometv --key-pass pass:hometv --out "$OUT" "$T/unsigned.apk"
apksigner verify "$OUT" && echo "готово: $OUT"
