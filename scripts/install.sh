#!/usr/bin/env bash
# Home TV — идемпотентная установка на Ubuntu Server LTS.
# Проверено на Intel NUC7i3BNB; рассчитано на любой мини-ПК x86_64 с GPU Intel или AMD
# (NVIDIA и ARM64 — без аппаратного декодирования/части приложений, см. README «Другие устройства»).
# Запуск: из каталога репозитория администратором с sudo:  ./scripts/install.sh
# Не меняет SSH, сеть и firewall. Изменяемые системные файлы сохраняются в /var/backups/home-tv/.
set -euo pipefail

TV_USER="${TV_USER:-tv}"
PREFIX=/opt/home-tv
REPO="$(cd "$(dirname "$0")/.." && pwd)"
BACKUP="/var/backups/home-tv/$(date +%Y%m%d-%H%M%S)"
log() { printf '\033[1;34m[home-tv]\033[0m %s\n' "$*"; }

ARCH="$(uname -m)"
case "$ARCH" in
  x86_64) LIBDIR=x86_64-linux-gnu ;;
  aarch64) LIBDIR=aarch64-linux-gnu
           echo "ВНИМАНИЕ: ARM64 — экспериментально: Plex HTPC и часть приложений Flathub есть только для x86_64" ;;
  *) echo "Нужна архитектура x86_64 (или экспериментально aarch64)"; exit 1 ;;
esac
# Видеокарта (первая с выводом изображения): intel | amd | nvidia | other
GPU=other
for v in /sys/class/drm/card[0-9]/device/vendor; do
  case "$(cat "$v" 2>/dev/null)" in
    0x8086) GPU=intel; break ;; 0x1002) GPU=amd; break ;; 0x10de) GPU=nvidia; break ;;
  esac
done
. /etc/os-release
[ "${ID}" = "ubuntu" ] || { echo "Поддерживается только Ubuntu"; exit 1; }
log "ОС: ${PRETTY_NAME}"
sudo -n true 2>/dev/null || { echo "Нужен sudo"; exit 1; }

backup() {  # backup <путь>: сохранить существующий файл перед изменением
  if sudo test -e "$1"; then sudo mkdir -p "$BACKUP$(dirname "$1")"; sudo cp -a "$1" "$BACKUP$1"; fi
}
install_file() {  # install_file <src> <dst> <mode> [owner]
  local src=$1 dst=$2 mode=$3 owner=${4:-root}
  if sudo test -f "$dst" && sudo cmp -s "$src" "$dst"; then return; fi
  backup "$dst"
  sudo install -D -m "$mode" -o "$owner" -g "$owner" "$src" "$dst"
  log "обновлён $dst"
}

log "Системные пакеты"
PKGS=(
  locales git curl ca-certificates rsync
  xserver-xorg-core xserver-xorg-input-libinput xinit x11-xserver-utils x11-utils xdotool wmctrl openbox unclutter-xfixes dbus-x11
  vainfo mesa-va-drivers mesa-vulkan-drivers libgl1-mesa-dri vulkan-tools
  pipewire pipewire-pulse pipewire-alsa wireplumber libspa-0.2-bluetooth alsa-utils rtkit libglib2.0-bin
  edid-decode libinput-tools evtest v4l-utils cec-utils inputattach iw bluez bluez-tools steam-devices
  fonts-noto-core fonts-noto-cjk fonts-noto-color-emoji
  python3-venv flatpak mpv scrot avahi-utils
  python3-fastapi python3-uvicorn python3-websockets python3-qrcode python3-cryptography
  uxplay avahi-daemon gstreamer1.0-plugins-bad gstreamer1.0-plugins-good gstreamer1.0-libav gstreamer1.0-vaapi gstreamer1.0-x gstreamer1.0-gl
  aapt
  python3-pyside6.qtquick python3-pyside6.qtqml python3-pyside6.qtgui python3-pyside6.qtnetwork python3-pyside6.qtsvg qt6-svg-plugins
  qml6-module-qtquick qml6-module-qtquick-window qml6-module-qtquick-effects qml6-module-qtquick-shapes qml6-module-qtquick-controls
  qml6-module-qtquick-layouts qml6-module-qtqml-workerscript qml6-module-qtquick-templates
)
case "$GPU" in
  intel) PKGS+=(intel-media-va-driver-non-free intel-gpu-tools) ;;   # VA-API iHD, intel_gpu_top
  amd) PKGS+=(radeontop) ;;                                          # VA-API radeonsi — mesa-va-drivers
esac
log "Архитектура $ARCH, видеокарта: $GPU"
missing=()
for p in "${PKGS[@]}"; do dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "install ok installed" || missing+=("$p"); done
if [ ${#missing[@]} -gt 0 ]; then
  sudo apt-get update -q
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends "${missing[@]}"
fi

log "Пользователь ${TV_USER}"
id "$TV_USER" >/dev/null 2>&1 || sudo useradd -m -s /bin/bash -c "Home TV" "$TV_USER"
sudo usermod -aG video,render,audio,dialout "$TV_USER"
TV_HOME=$(getent passwd "$TV_USER" | cut -d: -f6)
sudo loginctl enable-linger "$TV_USER"

log "Файлы проекта → ${PREFIX}"
sudo mkdir -p "$PREFIX"
sudo rsync -a --delete --exclude .git --exclude venv --exclude '__pycache__' --exclude '.pytest_cache' \
  "$REPO"/ "$PREFIX"/
sudo chown -R root:root "$PREFIX"
if [ ! -x "$PREFIX/venv/bin/python3" ]; then
  sudo python3 -m venv --system-site-packages "$PREFIX/venv"
fi
SITE=$("$PREFIX/venv/bin/python3" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
echo "$PREFIX/src" | sudo tee "$SITE/home_tv.pth" >/dev/null
sudo ln -sf "$PREFIX/bin/home-tv-ctl" /usr/local/bin/home-tv-ctl
sudo ln -sf "$PREFIX/bin/home-tv-doctor" /usr/local/bin/home-tv-doctor
sudo mkdir -p /etc/home-tv
# Настройки дома живут только на приставке (/etc/home-tv/config.toml), в git их нет.
# Установщик их не трогает; HOME_TV_SITE_CONFIG=<файл> — поставить свой (пример:
# deploy/site/config.example.toml). Город и Home Assistant можно задать и с пульта.
SITE_CONFIG="${HOME_TV_SITE_CONFIG:-}"
if [ -n "$SITE_CONFIG" ]; then
  install_file "$SITE_CONFIG" /etc/home-tv/config.toml 0644
else
  sudo test -f /etc/home-tv/config.toml || printf '# Локальные переопределения Home TV (см. %s/config/default.toml)\n' "$PREFIX" | sudo tee /etc/home-tv/config.toml >/dev/null
fi

# Токен Home Assistant: спрашивается один раз, только при интерактивном запуске.
# Пишется через stdin (не попадает в аргументы процессов и историю), файл 0600.
SECRETS="$TV_HOME/.config/home-tv/secrets.toml"
if ! sudo test -s "$SECRETS"; then
  if [ -t 0 ]; then
    printf 'Долгосрочный токен Home Assistant (Профиль → Безопасность; Enter — пропустить): '
    read -rs HA_TOKEN; echo
    if [ -n "$HA_TOKEN" ]; then
      sudo -u "$TV_USER" mkdir -p -m 0700 "$TV_HOME/.config/home-tv"
      ( umask 077; printf 'home_assistant_token = "%s"\n' "$HA_TOKEN" | sudo -u "$TV_USER" tee "$SECRETS" >/dev/null )
      sudo chmod 0600 "$SECRETS"
      log "токен HA сохранён в $SECRETS"
    fi
    unset HA_TOKEN
  else
    log "токен HA не задан: температура будет только из интернета (запустите install.sh в терминале, чтобы ввести)"
  fi
fi

# Часовой пояс (часы в шапке лаунчера): по умолчанию Москва, UTC+3
TZ_NAME="${HOME_TV_TIMEZONE:-Europe/Moscow}"
if [ "$(timedatectl show -p Timezone --value 2>/dev/null)" != "$TZ_NAME" ]; then
  sudo timedatectl set-timezone "$TZ_NAME" && log "часовой пояс: $TZ_NAME"
fi

# время: после сброса часов платы (RTC) chrony не мог проверить сертификат NTS с неверной
# датой — не было ни времени, ни HTTPS. nocerttimecheck — первая проверка без сверки срока
if [ -d /etc/chrony/conf.d ]; then
  install_file "$REPO/deploy/chrony/home-tv-nts.conf" /etc/chrony/conf.d/home-tv-nts.conf 0644
  sudo systemctl try-restart chrony
fi

# кнопка питания (пульт, HDMI-CEC при выключении телевизора) — сон; долгое нажатие — выключение
install_file "$REPO/deploy/logind/90-home-tv-power.conf" /etc/systemd/logind.conf.d/90-home-tv-power.conf 0644
# короткое Power — менеджеру (режим ожидания), logind его игнорирует; долгое — выключение.
# Глубокий сон (S3) по настройке: s2idle пробовали — после пробуждения чёрный экран.
sudo rm -f /etc/systemd/sleep.conf.d/90-home-tv.conf
sudo systemctl kill -s HUP systemd-logind

log "Автологин tty1 → Xorg → Openbox"
tmp=$(mktemp)
printf '[Service]\nExecStart=\nExecStart=-/sbin/agetty --autologin %s --noclear %%I $TERM\n' "$TV_USER" > "$tmp"
install_file "$tmp" /etc/systemd/system/getty@tty1.service.d/home-tv-autologin.conf 0644
# Старт Xorg сразу в 1080p на любом выходе (DP-1, HDMI-1…): имена выходов — из DRM
# (HDMI-A-1 у modesetting называется HDMI-1). Дальше разрешение ставит home-tv-display.
{
  echo "# Home TV: Xorg стартует в 1080p (разрешение из настроек ставит home-tv-display)"
  outs=""
  for c in /sys/class/drm/card[0-9]-*; do
    [ -e "$c/status" ] || continue
    n=$(basename "$c"); n=${n#card*-}; n=${n/HDMI-A-/HDMI-}; n=${n/DVI-D-/DVI-D-}
    case "$n" in Writeback*) continue ;; esac
    outs="$outs $n"
    printf 'Section "Monitor"\n    Identifier "%s"\n    Option "PreferredMode" "1920x1080"\nEndSection\n' "$n"
  done
  if [ "$GPU" != nvidia ]; then
    printf 'Section "Device"\n    Identifier "gpu"\n    Driver "modesetting"\n'
    for n in $outs; do printf '    Option "Monitor-%s" "%s"\n' "$n" "$n"; done
    printf 'EndSection\n'
  fi
} > "$tmp"
install_file "$tmp" /etc/X11/xorg.conf.d/10-home-tv-1080p.conf 0644
printf 'allowed_users=console\nneeds_root_rights=auto\n' > "$tmp"
install_file "$tmp" /etc/X11/Xwrapper.config 0644

cat > "$tmp" <<'EOF'
[ -f ~/.bashrc ] && . ~/.bashrc
if [ -z "$DISPLAY" ] && [ "$(tty)" = /dev/tty1 ]; then
  mkdir -p ~/.local/state
  exec startx -- -nolisten tcp vt1 >~/.local/state/xorg-session.log 2>&1
fi
EOF
install_file "$tmp" "$TV_HOME/.bash_profile" 0644 "$TV_USER"
cat > "$tmp" <<'EOF'
#!/bin/sh
export XDG_SESSION_TYPE=x11
systemctl --user import-environment DISPLAY XAUTHORITY XDG_SESSION_TYPE
dbus-update-activation-environment --systemd DISPLAY XAUTHORITY XDG_SESSION_TYPE
exec openbox-session
EOF
install_file "$tmp" "$TV_HOME/.xinitrc" 0755 "$TV_USER"
install_file "$REPO/deploy/openbox/autostart" "$TV_HOME/.config/openbox/autostart" 0644 "$TV_USER"
install_file "$REPO/deploy/openbox/rc.xml" "$TV_HOME/.config/openbox/rc.xml" 0644 "$TV_USER"
# звук: новые потоки не наследуют «заглушено» от прошлых (менеджер глушит фоновые приложения)
sudo -u "$TV_USER" mkdir -p "$TV_HOME/.config/wireplumber/wireplumber.conf.d"
install_file "$REPO/deploy/wireplumber/90-home-tv-no-restore.conf" \
  "$TV_HOME/.config/wireplumber/wireplumber.conf.d/90-home-tv-no-restore.conf" 0644 "$TV_USER"
rm -f "$tmp"

log "Пульт: кнопки питания пульта → TV Manager"
install_file "$REPO/deploy/udev/71-home-tv-remote.rules" /etc/udev/rules.d/71-home-tv-remote.rules 0644
# HDMI-CEC (Pulse-Eight): драйвер ядра через inputattach, кнопки пульта ТВ — hwdb
install_file "$REPO/deploy/udev/72-home-tv-cec.rules" /etc/udev/rules.d/72-home-tv-cec.rules 0644
install_file "$REPO/deploy/udev/73-home-tv-gamepads.rules" /etc/udev/rules.d/73-home-tv-gamepads.rules 0644
install_file "$REPO/deploy/systemd/system/home-tv-cec-attach.service" /etc/systemd/system/home-tv-cec-attach.service 0644
install_file "$REPO/deploy/hwdb/70-home-tv-cec.hwdb" /etc/udev/hwdb.d/70-home-tv-cec.hwdb 0644
install_file "$REPO/deploy/modprobe/home-tv-pulse8-cec.conf" /etc/modprobe.d/home-tv-pulse8-cec.conf 0644
sudo systemd-hwdb update
sudo udevadm control --reload

log "Пользовательские systemd-службы"
for u in "$REPO"/deploy/systemd/user/*; do
  install_file "$u" "$TV_HOME/.config/systemd/user/$(basename "$u")" 0644 "$TV_USER"
done
sudo chown -R "$TV_USER:$TV_USER" "$TV_HOME/.config" "$TV_HOME/.local" 2>/dev/null || true
TV_UID=$(id -u "$TV_USER")
as_tv() { sudo -u "$TV_USER" XDG_RUNTIME_DIR="/run/user/$TV_UID" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$TV_UID/bus" "$@"; }
as_tv systemctl --user daemon-reload
as_tv systemctl --user enable home-tv-manager.service home-tv-launcher.service home-tv-airplay.service home-tv-webremote.service home-tv-bt-agent.service >/dev/null

sudo systemctl daemon-reload
if pgrep -u "$TV_USER" -x openbox >/dev/null; then
  log "Сессия уже запущена: перезапуск служб Home TV"
  as_tv systemctl --user restart home-tv-manager.service
  as_tv systemctl --user restart home-tv-launcher.service
  as_tv systemctl --user restart home-tv-airplay.service
  as_tv systemctl --user restart home-tv-webremote.service
  as_tv env DISPLAY=:0 XAUTHORITY="$TV_HOME/.Xauthority" openbox --reconfigure 2>/dev/null || true
fi
[ -d "$BACKUP" ] && log "Резервные копии: $BACKUP"
log "Готово. Диагностика: home-tv-doctor"

# ---------- Приложения (этап 2) ----------
# Plex HTPC: официальный snap от Plex, Inc. (на Flathub — более старая сборка на runtime 23.08).
# YouTube: VacuumTube и Red с Flathub (сравнение клиентов — docs/research.md).
if [ "${HOME_TV_SKIP_APPS:-0}" != "1" ]; then
  log "Приложения из Flathub: Plex HTPC, YouTube, Chromium (Lampa), Steam Link, RetroArch, Kodi"
  sudo flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
  # по одному: на другой архитектуре части приложений на Flathub нет — остальные ставятся
  for app in tv.plex.PlexHTPC rocks.shy.VacuumTube org.chromium.Chromium \
             com.valvesoftware.SteamLink org.libretro.RetroArch tv.kodi.Kodi; do
    sudo flatpak install -y --noninteractive flathub "$app" ||
      log "ВНИМАНИЕ: $app не установлен (нет для $ARCH или ошибка Flathub) — плитка будет «не установлено»"
  done
  # Chromium (киоск веб-приложений): политики через расширение Flatpak
  # org.chromium.Chromium.Policy. HttpsOnlyMode=disallowed — Lampa открывается по HTTP
  # (TLS к lampa.mx у провайдера обрывается), иначе Chromium показывает предупреждение.
  install_file "$REPO/deploy/chromium/home-tv.json" \
    "/var/lib/flatpak/extension/org.chromium.Chromium.Policy.home-tv/$ARCH/1/policies/managed/home-tv.json" 0644
  # Расширение «Выход» для веб-приложений в киоске (Lampa сама окно не закрывает)
  EXT_DST="$TV_HOME/.var/app/org.chromium.Chromium/home-tv-extensions/exit"
  sudo -u "$TV_USER" mkdir -p "$EXT_DST"
  sudo rsync -a --delete --chown="$TV_USER:$TV_USER" "$REPO/deploy/chromium/exit-ext/" "$EXT_DST/"
  # Waydroid (Android-приложения для ТВ): официальный репозиторий repo.waydro.id
  # (ключ CI 7CE0331F71E0A238BB1002D70E406D181DCEE19C), cage — Wayland-киоск внутри X11.
  if [ "${HOME_TV_SKIP_WAYDROID:-0}" != "1" ]; then
    WD_FPR=7CE0331F71E0A238BB1002D70E406D181DCEE19C
    if [ ! -f /usr/share/keyrings/waydroid.gpg ]; then
      WD_TMP=$(mktemp -d)
      curl -fsSL -o "$WD_TMP/waydroid.gpg" https://repo.waydro.id/waydroid.gpg
      gpg --show-keys --with-colons "$WD_TMP/waydroid.gpg" | grep -q "^fpr:::::::::$WD_FPR:" \
        || { echo "ключ репозитория Waydroid не совпал" >&2; exit 1; }
      sudo install -m 0644 "$WD_TMP/waydroid.gpg" /usr/share/keyrings/waydroid.gpg
      rm -rf "$WD_TMP"
    fi
    . /etc/os-release
    echo "deb [signed-by=/usr/share/keyrings/waydroid.gpg] https://repo.waydro.id/ $VERSION_CODENAME main" \
      | sudo tee /etc/apt/sources.list.d/waydroid.list >/dev/null
    sudo apt-get update -q && sudo apt-get install -y -q waydroid cage
    echo binder_linux | sudo tee /etc/modules-load.d/home-tv-waydroid.conf >/dev/null
    echo "options binder_linux devices=binder,hwbinder,vndbinder" | sudo tee /etc/modprobe.d/home-tv-waydroid.conf >/dev/null
    sudo modprobe binder_linux devices=binder,hwbinder,vndbinder
    # образ LineageOS 20 без сервисов Google; waydroid сам сверяет SHA-256 с OTA ota.waydro.id
    [ -f /var/lib/waydroid/images/system.img ] || sudo waydroid init -s VANILLA
    # плотность 300: при 280 «наименьшая ширина» 617dp > 600dp, и ТВ-приложения
    # (Кинопоиск) включают планшетный интерфейс; 300 → 576dp, крупнее 280 всего на 7 %;
    # qemu.hw.mainkeys=1 — без экранной панели «Назад/Домой» (кнопки есть на пульте)
    WD_CFG=/var/lib/waydroid/waydroid.cfg WD_CHANGED=0
    for prop in "ro.sf.lcd_density = 300" "qemu.hw.mainkeys = 1"; do
      if ! sudo grep -qx "$prop" "$WD_CFG"; then
        sudo sed -i "/^${prop%% *} =/d; /^\[properties\]/a $prop" "$WD_CFG"; WD_CHANGED=1
      fi
    done
    [ "$WD_CHANGED" = 0 ] || sudo waydroid upgrade --offline
    # признак «телевизор» (leanback) в этом образе ломает SystemUI — не включаем
    # «Назад» пульта (Escape) — настоящая BACK в Android-приложениях
    sudo install -D -m 0644 "$REPO/deploy/waydroid/Vendor_0001_Product_0001.kl" \
      /var/lib/waydroid/overlay/system/usr/keylayout/Vendor_0001_Product_0001.kl
    # без верхней панели Android (часы/значки): статический оверлей ресурсов,
    # исходники deploy/waydroid/nostatusbar, сборка scripts/build-waydroid-overlay.sh
    sudo install -D -m 0644 "$REPO/deploy/waydroid/HomeTvNoStatusBar.apk" \
      /var/lib/waydroid/overlay/system/product/overlay/HomeTvNoStatusBar/HomeTvNoStatusBar.apk
    # ARM-трансляция (VK Видео для ТВ — только ARM): архив libndk скачивается вручную,
    # путь — HOME_TV_LIBNDK_ZIP (ссылка и md5 — в scripts/install-libndk.sh)
    if [ -n "${HOME_TV_LIBNDK_ZIP:-}" ]; then
      "$REPO/scripts/install-libndk.sh" "$HOME_TV_LIBNDK_ZIP"
    fi
    sudo systemctl enable --now waydroid-container
    # все разрешения Android-приложениям — после каждой установки/обновления
    install_file "$REPO/deploy/systemd/system/home-tv-waydroid-grant.service" \
      /etc/systemd/system/home-tv-waydroid-grant.service 0644
    WD_TMP=$(mktemp)
    sed "s|@TV_HOME@|$TV_HOME|" "$REPO/deploy/systemd/system/home-tv-waydroid-grant.path" > "$WD_TMP"
    install_file "$WD_TMP" /etc/systemd/system/home-tv-waydroid-grant.path 0644
    # закрытие Android-приложений (am force-stop) по заявкам плиток из каталога пользователя tv
    TV_RUNTIME="/run/user/$(id -u "$TV_USER")"
    for u in home-tv-waydroid-stop.path home-tv-waydroid-stop.service; do
      sed "s|@TV_RUNTIME@|$TV_RUNTIME|" "$REPO/deploy/systemd/system/$u" > "$WD_TMP"
      install_file "$WD_TMP" "/etc/systemd/system/$u" 0644
    done
    # Wi-Fi из настроек: заявки менеджера → root-помощник (wpa_supplicant@ + networkd, кабель не трогает)
    for u in home-tv-wifi.path home-tv-wifi.service; do
      sed -e "s|@TV_RUNTIME@|$TV_RUNTIME|" -e "s|@TV_UID@|$(id -u "$TV_USER")|" \
        "$REPO/deploy/systemd/system/$u" > "$WD_TMP"
      install_file "$WD_TMP" "/etc/systemd/system/$u" 0644
    done
    rm -f "$WD_TMP"
    sudo systemctl daemon-reload
    sudo systemctl enable --now home-tv-waydroid-grant.path home-tv-waydroid-stop.path home-tv-wifi.path
    # Android общий для всех Android-плиток: служба home-tv-android (одно окно cage).
    # APK (TV Launcher, RuStore TV, RUTUBE, Кинопоиск, VK Видео) — каталог HOME_TV_APK_DIR;
    # тот же скрипт ставит Android часовой пояс системы
    if [ -n "${HOME_TV_APK_DIR:-}" ]; then
      HOME_TV_USER="$TV_USER" "$REPO/scripts/install-android-apps.sh" "$HOME_TV_APK_DIR"
    fi
  fi
  # RetroArch: раскладка пульта (deploy/retroarch/home-tv.cfg подключается через --appendconfig)
  sudo -u "$TV_USER" mkdir -p "$TV_HOME/.var/app/org.libretro.RetroArch/config/retroarch"
  install_file "$REPO/deploy/retroarch/home-tv.cfg" \
    "$TV_HOME/.var/app/org.libretro.RetroArch/config/retroarch/home-tv.cfg" 0644 "$TV_USER"
  # Kodi: «Назад» пульта — на уровень вверх в меню, остановка при просмотре
  install_file "$REPO/deploy/kodi/home-tv.xml" \
    "$TV_HOME/.var/app/tv.kodi.Kodi/data/userdata/keymaps/home-tv.xml" 0644 "$TV_USER"
  # Всегда X11: у этих приложений X11 — «запасной» (fallback-x11), и как только окно Android
  # (cage) создаёт Wayland-сокет, Flatpak перестаёт давать им X11 — Kodi уходил в GBM без окна
  for app in tv.kodi.Kodi rocks.shy.VacuumTube org.libretro.RetroArch com.valvesoftware.SteamLink; do
    if flatpak info "$app" >/dev/null 2>&1; then sudo flatpak override --socket=x11 --nosocket=wayland "$app"; fi
  done
  # CEC в Kodi выключен: адаптер держит система (драйвер ядра), пульт ТВ — обычные клавиши
  install_file "$REPO/deploy/kodi/usb_2548_1002_CEC_Adapter.xml" \
    "$TV_HOME/.var/app/tv.kodi.Kodi/data/userdata/peripheral_data/usb_2548_1002_CEC_Adapter.xml" 0644 "$TV_USER"
  # Kodi: главное меню Estuary — «Видео» выше «Дополнений» (копия встроенной обложки)
  ESTUARY=/var/lib/flatpak/app/tv.kodi.Kodi/current/active/files/share/kodi/addons/skin.estuary
  if [ -d "$ESTUARY" ]; then
    sudo -u "$TV_USER" python3 "$PREFIX/deploy/kodi/patch_estuary.py" "$ESTUARY" \
      "$TV_HOME/.var/app/tv.kodi.Kodi/data/addons/skin.estuary"
  fi
  # Plex HTPC: аппаратное декодирование (VA-API). Скрипт /app/bin/Plex жёстко задаёт
  # LIBVA_DRIVERS_PATH=/app/lib/dri, где драйвера нет. Делаем копию скрипта с путём к
  # iHD из расширения org.freedesktop.Platform.VAAPI.Intel; манифест запускает её через
  # --command. Копия пересоздаётся при каждой установке (следует за обновлениями Plex).
  case "$GPU" in
    intel) VA_DIR=/usr/lib/$LIBDIR/dri/intel-vaapi-driver; VA_NAME=iHD ;;   # расширение VAAPI.Intel
    amd) VA_DIR=/usr/lib/$LIBDIR/dri; VA_NAME=radeonsi ;;                   # Mesa из GL-расширения
    *) VA_DIR=/usr/lib/$LIBDIR/dri; VA_NAME="" ;;
  esac
  PLEX_WRAP="$TV_HOME/.var/app/tv.plex.PlexHTPC/home-tv/Plex"
  PLEX_ORIG=/var/lib/flatpak/app/tv.plex.PlexHTPC/current/active/files/bin/Plex
  if grep -q '^export LIBVA_DRIVERS_PATH=' "$PLEX_ORIG" && grep -q '^BASE_DIR=' "$PLEX_ORIG"; then
    sudo -u "$TV_USER" mkdir -p "$(dirname "$PLEX_WRAP")"
    sed -e "s|^BASE_DIR=.*|BASE_DIR=/app|" \
        -e "s|^export LIBVA_DRIVERS_PATH=.*|export LIBVA_DRIVERS_PATH=$VA_DIR${VA_NAME:+\\nexport LIBVA_DRIVER_NAME=$VA_NAME}|" \
        "$PLEX_ORIG" | sudo -u "$TV_USER" tee "$PLEX_WRAP" >/dev/null
    sudo chmod 0755 "$PLEX_WRAP"
    log "Plex: VA-API через $PLEX_WRAP"
  else
    log "ВНИМАНИЕ: скрипт Plex изменился — аппаратное декодирование не настроено, проверьте $PLEX_ORIG"
  fi
  as_tv flatpak override --user --reset tv.plex.PlexHTPC || true  # убрать прежние переопределения env
  # Plex: своя заставка выключена — иначе она включается, пока Plex свёрнут в фоне.
  # Ключ [web] Screensaver в plex.ini; правим только при остановленном Plex (он перезаписывает файл).
  PLEX_INI="$TV_HOME/.var/app/tv.plex.PlexHTPC/data/plex/plex.ini"
  if sudo test -f "$PLEX_INI" && ! pgrep -u "$TV_USER" -f /app/bin/plex-bin >/dev/null; then
    if sudo grep -q '^Screensaver=' "$PLEX_INI"; then
      sudo sed -i 's/^Screensaver=.*/Screensaver=0/' "$PLEX_INI"
    elif sudo grep -q '^\[web\]$' "$PLEX_INI"; then
      sudo sed -i '/^\[web\]$/a Screensaver=0' "$PLEX_INI"
    fi
  fi
fi
