#!/bin/sh
# ARM-трансляция (libndk_translation от Google, из образов ChromeOS) для Android в Waydroid:
# x86-образ LineageOS 20 сам не запускает ARM-приложения (VK Видео для ТВ — только ARM).
# Запуск от администратора: scripts/install-libndk.sh <архив.zip>
# Архив скачивается вручную (скрипт ничего не качает), версия для Android 13:
#   https://github.com/supremegamers/vendor_google_proprietary_ndk_translation-prebuilt/archive/68734c52556d3d7a6db34c603dd9276915c29f2f.zip
# md5 сверяется с тем же значением, что в waydroid_script (stuff/ndk.py). Делает то же, что
# waydroid_script: prebuilts/ → оверлей /system, свойства native bridge в waydroid.cfg;
# без resetprop — свойства из waydroid.cfg и так попадают в образ через «waydroid upgrade --offline».
# После установки нужен перезапуск контейнера: systemctl restart waydroid-container.
set -eu
ZIP="${1:?архив libndk .zip}"
MD5=0b2207c490fcb400aa5c87fcf0d52d38
OVL=/var/lib/waydroid/overlay/system
CFG=/var/lib/waydroid/waydroid.cfg

[ "$(md5sum "$ZIP" | cut -d' ' -f1)" = "$MD5" ] || { echo "md5 архива не совпадает" >&2; exit 1; }
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
python3 -I - "$ZIP" "$TMP" <<'EOF'
import sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
for n in z.namelist():
    if n.startswith("/") or ".." in n.split("/"):
        sys.exit("подозрительный путь в архиве: " + n)
z.extractall(sys.argv[2])
EOF
SRC=$(echo "$TMP"/vendor_google_proprietary_ndk_translation-prebuilt-*/prebuilts)
[ -d "$SRC/lib64" ] || { echo "в архиве нет prebuilts/" >&2; exit 1; }

sudo mkdir -p "$OVL"
sudo cp -r --no-preserve=ownership,mode "$SRC"/. "$OVL"/
# права как в образе: владелец root, каталоги 755, файлы 644, исполняемые в bin/ — 755 (группа shell)
sudo chown -R root:root "$OVL/bin" "$OVL/etc" "$OVL/lib" "$OVL/lib64"
sudo find "$OVL/bin" "$OVL/etc" "$OVL/lib" "$OVL/lib64" -type d -exec chmod 755 {} +
sudo find "$OVL/etc" "$OVL/lib" "$OVL/lib64" -type f -exec chmod 644 {} +
sudo find "$OVL/bin" -type f -exec chown root:2000 {} + -exec chmod 755 {} +

CHANGED=0
for prop in \
  "ro.product.cpu.abilist = x86_64,x86,arm64-v8a,armeabi-v7a,armeabi" \
  "ro.product.cpu.abilist32 = x86,armeabi-v7a,armeabi" \
  "ro.product.cpu.abilist64 = x86_64,arm64-v8a" \
  "ro.dalvik.vm.native.bridge = libndk_translation.so" \
  "ro.enable.native.bridge.exec = 1" \
  "ro.vendor.enable.native.bridge.exec = 1" \
  "ro.vendor.enable.native.bridge.exec64 = 1" \
  "ro.ndk_translation.version = 0.2.3" \
  "ro.dalvik.vm.isa.arm = x86" \
  "ro.dalvik.vm.isa.arm64 = x86_64"; do
  if ! sudo grep -qxF "$prop" "$CFG"; then
    sudo sed -i "/^${prop%% *} =/d; /^\[properties\]/a $prop" "$CFG"; CHANGED=1
  fi
done
[ "$CHANGED" = 0 ] || sudo waydroid upgrade --offline
echo "libndk установлен; перезапустите контейнер: sudo systemctl restart waydroid-container"
