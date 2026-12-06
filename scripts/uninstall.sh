#!/usr/bin/env bash
# Home TV — удаление. Восстанавливает автологин/Xorg к состоянию до установки.
# Пользовательские данные (/home/tv, профили приложений) НЕ удаляются без --purge-user.
set -euo pipefail
TV_USER="${TV_USER:-tv}"
TV_UID=$(id -u "$TV_USER" 2>/dev/null || echo "")
log() { printf '\033[1;34m[home-tv]\033[0m %s\n' "$*"; }

if [ -n "$TV_UID" ]; then
  sudo -u "$TV_USER" XDG_RUNTIME_DIR="/run/user/$TV_UID" systemctl --user disable --now \
    home-tv-launcher.service home-tv-manager.service 2>/dev/null || true
fi
sudo rm -f /etc/systemd/system/getty@tty1.service.d/home-tv-autologin.conf
sudo rmdir /etc/systemd/system/getty@tty1.service.d 2>/dev/null || true
sudo rm -f /etc/X11/xorg.conf.d/10-home-tv-1080p.conf /etc/udev/rules.d/71-home-tv-remote.rules
sudo rm -f /usr/local/bin/home-tv-ctl /usr/local/bin/home-tv-doctor
sudo rm -rf /opt/home-tv
sudo systemctl daemon-reload
log "Системные файлы Home TV удалены. Резервные копии остаются в /var/backups/home-tv/."
log "/etc/home-tv сохранён (ваши настройки). Удалить: sudo rm -rf /etc/home-tv"
if [ "${1:-}" = "--purge-user" ]; then
  read -r -p "Удалить пользователя $TV_USER и ВСЕ его данные (авторизации приложений)? [yes/N] " ans
  [ "$ans" = "yes" ] && sudo loginctl disable-linger "$TV_USER" && sudo userdel -r "$TV_USER" && log "Пользователь удалён"
fi
log "Перезапустите tty1 или перезагрузите NUC, чтобы выйти из ТВ-сессии."
