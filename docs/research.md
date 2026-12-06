# Исследование готовых решений (раздел 0)

Дата проверки: 2026-12-06. Метаданные — GitHub API (последний коммит, лицензия, релизы).
Статусы: **И** — проверено по исходникам/README, **С** — собрано, **З** — запущено, **N** — проверено на NUC, **Б** — заблокировано.

## Оболочки Linux TV

| Проект | Commit | Язык / лицензия | Последний push | Статус | Вывод |
|---|---|---|---|---|---|
| Dgmtnz/LauncherTV | dd5ebe3 | PySide6+QML / **нет файла LICENSE** (в README бейдж MIT) | 2026-04-04 | И | Ближе всего по стеку (QML, X11/Openbox, Home через Menu-клавишу), ~1500 строк, нет менеджера/IPC/манифестов. Без лицензии код заимствовать нельзя. Запуск на NUC не выполнялся (политика: не запускать непроверенный сторонний код). |
| Darkvinx88/TvLauncher | dc3405c | PyQt6 Widgets / MIT | 2026-11-22 | И | ~18,5 тыс. строк, Windows-first (`winreg`), Linux в отдельной ветке, pygame для геймпада, автоскачивание обложек. Widgets не подходят для плавного tvOS-фокуса на GPU. Можно брать идеи ремаппинга (MIT). |
| complexlogic/flex-launcher | cc0d987 | C/SDL / Unlicense | 2026-07-07 (релиз v2.2 от 2024-11) | И | Лёгкий, есть .deb, пульт/геймпад. Конфиг-ориентированный, ограниченные анимации, нет Top Shelf/состояний приложений. |
| KDE/plasma-bigscreen | 701ab04 | QML / GPL | 2026-12-06 | И | Полноценная оболочка, но тянет Plasma/KWin Wayland, тяжела для i3-7100U и меняет модель окон/Home. |
| harm0nic/HDLounge | 2ce48a2 | Python / GPL-3.0 | 2026-09-24 | И | GNOME Bigscreen — требует GNOME Shell. |
| jamesread/BiscuitTin | 0534d9a | Go/OpenGL / AGPL-3.0 | 2026-11-17 (Flatpak 1.4.1) | И | Есть веб-пульт и диагностика геймпадов; дизайн и расширение потребовали бы переписывания на Go; AGPL. |
| praxham/WebTV | dc1a91f | TypeScript / нет лицензии | 2026-10-22 | И | Лаунчер как веб-сайт; нужен браузер в kiosk. |
| JustMrKoala/IPTV-Client | b2d88cc | Kotlin / нет лицензии | 2026-11-07 | И | IPTV-интерфейс, вне объёма. |

**Решение:** собственная лёгкая оболочка PySide6/QML (запасной путь из ТЗ обоснован: подходящая по стеку основа без лицензии, остальные — другой стек/тяжёлые/без tvOS-дизайна). См. decisions.md.

## YouTube

| Проект | Commit | Лицензия | Релиз | Статус | Заметки |
|---|---|---|---|---|---|
| shy1132/VacuumTube | d50fcf5 | MIT | v2.1.1 (2026-11-17), Flatpak `rocks.shy.VacuumTube`, .deb | И | Electron + YouTube Leanback, геймпад. Базовый резервный вариант. |
| keshavbhatt/red | a46153d | GPL-3.0 | v10.4.1 (2026-12-01), Flatpak `com.ktechpit.red` | И | Qt 6 нативный, TV mode (`--tv`). Кандидат №1 по ресурсам. |
| coderastic/CatTube | 7ace1f6 | MIT | v1.0.4, Flatpak/AppImage с sha256 | И | Rust, воспроизведение через mpv (VA-API контролируем), вход по коду ТВ. Кандидат №1 по контролю качества. |
| fletcherholt/decktube | 6dd0fb6 | MIT | — | И | Под Steam Deck. |
| Properrr/deckback | 433335c | Apache-2.0 | — | И | Cobalt — требует сборки Chromium-движка. |

Практическое сравнение (VA-API VP9, лимит 1080p, пульт, Home) — следующий этап.

## HDRezka

| Проект | Commit | Лицензия | Релиз | Статус | Заметки |
|---|---|---|---|---|---|
| lilproskater/hdrezka-client-releases | 7fb7e38 | нет / только бинарники | 2.6.0 (2026-12-01) AppImage 92 МБ | И | Исходников в репозитории нет (только релизы, Electron). Проверить происхождение перед запуском. |
| thecapibara/RDX | 90274f6 | GPL-3.0 | v1.5.2 (.deb/.AppImage с подписями) | И | Tauri v2, ТВ-интерфейс, передача в MPV; на Linux софт-декод GStreamer по умолчанию. |
| sachesi/movo | 42d9569 | GPL-3.0 | — | И | Rust GTK4 + Android. |
| Владельца: HDRezkaTV (tvOS) | — | — | — | И (не начато) | Образец логики/навигации для порта. |

## Прочее
| Проект | Commit | Лицензия | Заметки |
|---|---|---|---|
| xbmc/xbmc | 0b6d749 | GPL-2.0 | Kodi — из репозитория Ubuntu/PPA, проверка версии на этапе Kodi |
| croneter/PlexKodiConnect | aab8dbf | GPL-2.0 | Совместимость с версией Kodi проверить до установки |
| FDH2/UxPlay | dcbeb07 | GPL-3.0 | AirPlay-приёмник |
| libretro/RetroArch | 5f4d9a3 | GPL-3.0 | |
| yuliskov/SmartTube | 000488b | MIT | Для Waydroid-ATV |
| WayDroid-ATV/waydroid-androidtv-builds | a4d6a6c | GPL-3.0 | Образы ATV с VA-API/Widevine L3 |
