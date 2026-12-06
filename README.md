# Home TV для Intel NUC

ТВ-приставка на Ubuntu Server LTS: автологин → Xorg + Openbox → полноэкранный лаунчер в стиле tvOS
и TV Manager, управляющий приложениями. Всё — с пульта.

**Статус:** этап 1 из 6 — базовая сессия, менеджер, лаунчер и реестр модулей работают на NUC.
Клиентские приложения ещё не установлены (плитки помечены «не установлено»).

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
