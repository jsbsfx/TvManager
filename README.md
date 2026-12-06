# Home TV для Intel NUC

ТВ-приставка на Ubuntu Server LTS: автологин → Xorg + Openbox → полноэкранный лаунчер в стиле tvOS
и TV Manager, управляющий приложениями. Всё — с пульта.

**Статус:** работают Plex HTPC, YouTube (VacuumTube), Lampa (Chromium-киоск + TorrServer),
Steam Link, RetroArch, Kodi, приёмник AirPlay (UxPlay) и веб-пульт. Ещё не сделаны: HDRezka, Кинопоиск/
RUTUBE/VK (Waydroid), заставки, привязка Bluetooth-геймпадов из настроек лаунчера. Подробности и что не проверено — `docs/decisions.md`.

## Установка / обновление
```bash
git clone <репозиторий> ~/home-tv && cd ~/home-tv
./scripts/install.sh        # идемпотентно; резервные копии в /var/backups/home-tv/
home-tv-doctor              # диагностика (запускать от пользователя tv: sudo -u tv -i home-tv-doctor)
```
Удаление: `./scripts/uninstall.sh` (данные пользователя tv сохраняются; `--purge-user` — с подтверждением).

## Управление
| Кнопка | Действие |
|---|---|
| Стрелки / OK | навигация / запуск |
| Back (Esc) | назад, закрыть панель |
| Menu | настройки |
| Home (XF86HomePage), Ctrl+Alt+H | глобальный возврат в лаунчер |
| Громкость/Mute | системный звук (PipeWire) |
| Вверх из первого ряда | часы, настройки, питание |

Аварийная консоль: Ctrl+Alt+F2. SSH не изменяется установщиком.

## AirPlay
iPhone/iPad: Пункт управления → «Повтор экрана» → «Home TV». PIN для первого подключения
показан на плитке «AirPlay». Служба: `systemctl --user status home-tv-airplay` (от пользователя tv).

## Веб-пульт
Настройки лаунчера → «Веб-пульт с телефона» → на ТВ появятся QR-код и шестизначный код (2 минуты).
Отсканируйте QR камерой iPhone (откроется `http://<IP>:8088/`) и введите код. Дальше Safari →
«Поделиться» → «На экран „Домой“». HTTPS (`:8443`) необязателен: нужен сертификат «Home TV Local CA»
со страницы пульта («⋯»). Порт 8080 занят Kodi. Служба: `systemctl --user status home-tv-webremote`.

## Структура
- `src/home_tv/manager` — TV Manager (IPC, жизненный цикл, окна, звук, питание, адаптеры)
- `src/home_tv/launcher` — QML-лаунчер и мост IPC
- `apps/<id>/manifest.json` — модули приложений (схема: `schema/manifest.schema.json`, описание в `src/home_tv/manifest.py`)
- `config/default.toml` — настройки по умолчанию; переопределения в `/etc/home-tv/config.toml`
- `docs/` — исследование, решения, скриншоты

## Добавление приложения без изменения лаунчера
Создайте `~/.local/share/home-tv/apps/<id>/manifest.json` (+ `icon.svg`) и выполните `home-tv-ctl rescan`.

## Тесты
```bash
python3 -m pytest -q
```
