#!/bin/sh
# Сборка оверлея deploy/waydroid/nostatusbar → deploy/waydroid/HomeTvNoStatusBar.apk.
# Нужны: aapt2, apksigner (apt), framework-res.apk из запущенного Waydroid (берётся сам).
# aapt2 (не aapt): старый aapt выбрасывает android:isStatic.
# Подпись — одноразовый ключ: для предустановленного статического оверлея годится любой.
set -eu
REPO=$(cd "$(dirname "$0")/.." && pwd)
SRC="$REPO/deploy/waydroid/nostatusbar"
OUT="$REPO/deploy/waydroid/HomeTvNoStatusBar.apk"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
sudo waydroid shell -- cat /system/framework/framework-res.apk > "$T/framework-res.apk"
aapt2 compile --dir "$SRC/res" -o "$T/res.zip"
aapt2 link -o "$T/unsigned.apk" -I "$T/framework-res.apk" --manifest "$SRC/AndroidManifest.xml" "$T/res.zip"
keytool -genkeypair -keystore "$T/k.jks" -storepass hometv -keypass hometv -alias o \
    -keyalg RSA -keysize 2048 -validity 36500 -dname "CN=Home TV overlay" >/dev/null 2>&1
apksigner sign --ks "$T/k.jks" --ks-pass pass:hometv --key-pass pass:hometv --out "$OUT" "$T/unsigned.apk"
apksigner verify "$OUT" && echo "готово: $OUT"
