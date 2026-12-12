#!/bin/sh
# Ставит APK из каталога в Android (Waydroid) и делает TV Launcher домашним экраном.
# Запуск от администратора: scripts/install-android-apps.sh <каталог с *.apk>
# Заодно ставит Android часовой пояс системы и 24-часовой формат времени.
# APK скачиваются вручную из официальных источников (F-Droid — TV Launcher,
# RuStore TV, RUTUBE TV, Кинопоиск) — скрипт ничего не скачивает.
# Android поднимается службой home-tv-android (пользователь tv); разрешения
# новым приложениям выдаёт home-tv-waydroid-grant.path.
set -eu
DIR="${1:?каталог с APK}"
TV_USER="${HOME_TV_USER:-tv}"
TV_UID=$(id -u "$TV_USER")
E="sudo -u $TV_USER env XDG_RUNTIME_DIR=/run/user/$TV_UID DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$TV_UID/bus"

$E systemctl --user start home-tv-android.service
i=0
until sudo waydroid status 2>/dev/null | grep -q "Session:.*RUNNING" \
      && sudo waydroid shell -- getprop sys.boot_completed 2>/dev/null | grep -qx 1; do
  i=$((i + 1)); [ "$i" -le 120 ] || { echo "Android не загрузился" >&2; exit 1; }
  sleep 1
done
for apk in "$DIR"/*.apk; do
  [ -f "$apk" ] || continue
  echo "ставлю $(basename "$apk")"
  $E waydroid app install "$apk"
done
sleep 3
if sudo waydroid shell -- pm list packages com.tvlauncher | grep -qx "package:com.tvlauncher"; then
  sudo waydroid shell -- cmd package set-home-activity com.tvlauncher/.MainActivity
fi
# часовой пояс Android = часовой пояс системы (иначе в Android GMT); хранится в данных Android
HOST_TZ=$(timedatectl show -p Timezone --value 2>/dev/null)
if [ -n "$HOST_TZ" ]; then
  sudo waydroid shell -- cmd time_zone_detector set_auto_detection_enabled false
  sudo waydroid shell -- cmd time_zone_detector suggest_manual_time_zone --zone_id "$HOST_TZ" >/dev/null
fi
# язык Android = язык системы (ru_RU.UTF-8 → ru-RU); применяется при следующем запуске Android
HOST_LANG=$(localectl status 2>/dev/null | sed -n 's/.*LANG=\([a-z]*\)_\([A-Z]*\).*/\1-\2/p' | head -1)
[ -z "$HOST_LANG" ] || sudo waydroid shell -- setprop persist.sys.locale "$HOST_LANG"
# громкость музыки Android — максимум (0 дБ): общую громкость задаёт пульт на стороне системы;
# по умолчанию 5/15 = −33 дБ — на тихом телевизоре Android-приложения почти не слышно
sudo waydroid shell -- cmd media_session volume --stream 3 --set 15 >/dev/null
# 24-часовой формат времени
sudo waydroid shell -- settings put system time_12_24 24
