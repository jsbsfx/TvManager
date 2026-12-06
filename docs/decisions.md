# Принятые решения

1. **Графика: Xorg + Openbox** (не Wayland). Причины: глобальный Home через X11 grab в Openbox, EWMH-управление окнами (wmctrl/xdotool), совместимость Steam Link/Kodi/Chromium. Проверено на NUC: 1920×1080@60 на DP-1 после холодной перезагрузки.
2. **Выход HDMI = DP-1.** На NUC7i3BNB HDMI 2.0 выведен через LSPCON и виден в DRM как DP-1. Ограничение 1080p задано в Xorg (`PreferredMode`) и в autostart (xrandr) — EDID монитора предлагает 3840×2160 как preferred.
3. **Лаунчер — собственный PySide6/QML** (Qt 6.10 из репозитория Ubuntu, venv с `--system-site-packages`). Причины — см. research.md. Измерено на NUC: ~0–2 % CPU в простое, ~175 МБ RSS.
4. **TV Manager — отдельная пользовательская служба** (asyncio, Unix-сокет 0600, проверка UID через SO_PEERCRED, NDJSON-протокол v1).
5. **Пауза при Home:** только подтверждённые механизмы (MPRIS Pause без toggle). Если пауза не поддерживается — глушение аудиопотоков приложения в PipeWire (по PID); видео при этом продолжается — ограничение отображается.
6. **Модули** — каталоги `apps/<id>/manifest.json` + иконка; пользовательские в `~/.local/share/home-tv/apps` перекрывают системные. Запуск только argv, `shell` запрещён.
7. **Иконки** — собственные векторные глифы (без фирменных логотипов). Официальные логотипы владелец может положить в каталог модуля.
8. Python 3.14 (фактический в Ubuntu 26.04) вместо 3.12 из ТЗ.

## 2026-12-06: Plex и YouTube — итоговый выбор

- **Plex**: Flatpak `tv.plex.PlexHTPC` (Flathub). Snap `plex-htpc` 1.71.1 давал чёрный
  экран на этом NUC (внутри snap устаревшая Mesa 21.2.6); Flatpak использует
  актуальные GL-расширения Flathub и отрисовывает интерфейс. Snap удалён.
- **YouTube**: Flatpak `rocks.shy.VacuumTube` — пользователь подтвердил, что работает
  как нужно. Red, CatTube и YouTube ATV через Waydroid не нужны: модуль `youtube-atv`
  удалён, Red деинсталлирован, CatTube не скачивался.
- **Пауза**: при Home ролик ставится на паузу через MPRIS (сопоставление по
  `media.match`, т.к. PID внутри Flatpak не совпадает с хостовым). Автовозобновления
  нет — пауза снимается вручную. Если плеера MPRIS нет (Plex на экране входа),
  звук потоков приложения глушится и возвращается при возврате в приложение.
- **Пауза Plex**: у Plex HTPC нет MPRIS и локального API плеера (Companion идёт через
  PMS). Менеджер шлёт окну клавишу из `media.pause_key` (`ctrl+p` — во встроенной
  раскладке Plex это команда `pause`, не toggle) через XTEST. Проверено с пульта:
  Home → `playback state changed to: paused`.
- **Остановка Flatpak-приложений**: PID окна (_NET_WM_PID) и MPRIS у Flatpak — из
  namespace песочницы; на хосте это чужие процессы. Менеджер берёт хостовые PID только
  из cgroup `app-flatpak-<id>-*.scope` своего пользователя и останавливает через
  `flatpak kill`. (Ошибка найдена при остановке Plex: попытка kill PID 5 → EPERM.)
- **VA-API в Plex HTPC**: `/app/bin/Plex` жёстко задаёт `LIBVA_DRIVERS_PATH=/app/lib/dri`
  (драйвера там нет → программное декодирование). install.sh создаёт копию скрипта
  с путём к iHD из расширения VAAPI.Intel, манифест запускает её через `--command`.
  Проверка на воспроизведении — после перезапуска Plex.

## 2026-12-06: Lampa

- **Клиент**: веб-приложение Lampa в Chromium (Flatpak `org.chromium.Chromium` 158,
  Flathub) в режиме киоска, отдельный профиль `~/.var/app/org.chromium.Chromium/home-tv-profiles/lampa`,
  WM_CLASS `home-tv-lampa`. Обёртка `bin/home-tv-chromium-app <id>` берёт URL из `[<id>] url`
  и проверяет схему (только http/https). Sandbox Chromium не отключается.
- **HTTP вместо HTTPS**: TLS к lampa.mx у провайдера обрывается (handshake failure на
  Cloudflare), по HTTP приложение отдаётся целиком. Заодно нет mixed content с TorrServer
  (`http://192.168.1.100:8090`, MatriX.145.1). Предупреждение HTTPS-First отключено политикой
  `HttpsOnlyMode=disallowed` (расширение Flatpak `org.chromium.Chromium.Policy.home-tv`,
  файл `deploy/chromium/home-tv.json`) — она действует только на Chromium этого NUC.
- **Доступ к TorrServer**: Chromium (Local/Private Network Access) блокирует запросы
  публичного сайта к адресам домашней сети, а для HTTP-страниц — вообще (не secure context).
  Проверено headless-тестом (`--ip-address-space-overrides`): без политик — `Permission was
  denied ... local address space` / `not a secure context`. Решение — политики
  `OverrideSecurityRestrictionsOnInsecureOrigin` и `LocalNetworkAccessAllowedForUrls`
  только для `http://lampa.mx`; после них запрос к `http://192.168.1.100:8090/echo` проходит.
- **Выход из Lampa**: в браузерной версии Lampa «Выход» (ядро и плагин «Выход в меню»)
  ничего не закрывает — команды выхода есть только для ТВ-платформ. Расширение Chromium
  `deploy/chromium/exit-ext` ловит `Lampa.Activity.out()` (меню «Выход») и выход ядра
  («Назад» → «Выйти? Да»: последовательность проверок `Lampa.Platform.is()` по всем ТВ-платформам)
  и закрывает окно; менеджер
  видит завершение и показывает лаунчер. Проверено headless-тестом.
- **Внешний MPV**: в браузерной версии Lampa запуск внешнего плеера не предусмотрен (это
  возможности Android/desktop-сборок); используется встроенный HTML5-плеер. Bridge к MPV
  не делался, чтобы не выдумывать API Lampa.
- **Процессы**: окно Chromium в Flatpak сообщает PID песочницы; менеджер находит процессы
  по командной строке (`window.process_match`: `--class=home-tv-lampa`).
- Проверено на NUC: воспроизведение через TorrServer, VA-API в Chromium (intel_gpu_top:
  VCS 4–5%), пауза по Home через MPRIS (Identity «Chromium»), выход через меню Lampa.

## 2026-12-06: выгрузка простаивающих фоновых приложений

- `[apps] background_policy = "unload"`, `unload_after_min = 30`: приложение, ушедшее в
  фон (Home или запуск другого), закрывается, если пробыло в фоне дольше 30 минут и
  ничего не воспроизводит (по MPRIS; без MPRIS — считается, что не играет: звук такого
  приложения менеджер уже заглушил). Если играет — отсчёт начинается заново.
- Не выгружаются: службы (`kind = "service"`) и id из `keep_alive`. Приёмник AirPlay —
  отдельная systemd-служба, менеджер его не выгружает; плитка AirPlay — обычный экран.
- Причина: Plex HTPC в простое в фоне занимает ~50% одного ядра.
- Ограничение: приложения, запущенные до старта менеджера (после его перезапуска), менеджер
  не отслеживает, пока их не откроют из лаунчера.

## 2026-12-06: Steam Link, RetroArch, Kodi

- Все три — Flatpak с Flathub (`com.valvesoftware.SteamLink`, `org.libretro.RetroArch`,
  `tv.kodi.Kodi`); проверено, что запускаются из лаунчера во весь экран и закрываются менеджером.
- RetroArch: дополнительный конфиг `deploy/retroarch/home-tv.cfg` (`--appendconfig`):
  Esc — «назад» в меню, а не выход из эмулятора; пауза при потере фокуса (Home).
  Проверено: двойной Esc не закрывает RetroArch.
- Kodi: язык интерфейса по умолчанию английский; русский ставится из репозитория Kodi
  (Settings → Interface → Regional → Language). Пауза по Home для Kodi пока не реализована
  (нет MPRIS; JSON-RPC требует включённого веб-сервера) — будет на этапе Kodi/PlexKodiConnect.
- Steam Link: явной паузы нет — используется глушение звука (стрим игры не останавливается).

## 2026-12-06: AirPlay (UxPlay)

- Приёмник — UxPlay 1.73 из Ubuntu (`uxplay`), запускается пользовательской службой
  `home-tv-airplay.service` (`home-tv-airplay serve` → `exec uxplay`), имя «Home TV»,
  объявление через avahi (`_airplay._tcp`, `_raop._tcp` — проверено `avahi-browse`).
- Доступ по PIN (`[airplay] require_pin = true`): PIN из 4 цифр создаётся один раз в
  `~/.config/home-tv/airplay.pin` (0600) и показывается на экране плитки «AirPlay»;
  с `-reg` UxPlay запоминает устройства, уже вводившие PIN.
- Менеджер следит за сеансом (окно процесса uxplay или файл `~/.uxplay.dacp`, `-dacp`):
  при начале — пауза текущего приложения и вывод окна UxPlay вперёд (один раз, чтобы
  Home во время сеанса работал); по окончании — лаунчер, если ничего не открыто.
- Видео: `decodebin` (подхватывает VA-API, если доступен) → `autovideosink` (xvimagesink).
  Межсетевой экран не менялся (на NUC правил нет).
- Окно видео UxPlay — класс `GStreamer`; `-fs` с xvimagesink не срабатывает, поэтому
  полноэкранность задают правило Openbox и менеджер (`wmctrl -b add,fullscreen`). Окно ищется
  через `xdotool search --class` (в WM_CLASS «Home TV» есть пробел — `wmctrl -lx` его ломает).
  При начале сеанса информационная плитка AirPlay закрывается, иначе она перекрывает видео.
  Конец сеанса — после ~8 с без клиента (iPhone кратко переподключается).
- `-hls` (`[airplay] hls = true`): видео из приложения YouTube на iPhone передаётся ссылкой на
  HLS-поток; без `-hls` UxPlay принимал его только как звук (проверено по логу).
  Проверено с iPhone: видео YouTube идёт, VP9 декодируется аппаратно (`vavp9dec`), перемотка
  с телефона работает. Один раз воспроизведение застыло на первом кадре после стартовой
  перемотки; причина не установлена (диагностика: `GST_DEBUG=2` в окружении службы).
- Проверено с iPhone: повтор экрана во весь экран (вертикальное видео — по центру с полями).
  Не проверено: нагрузка CPU, звук, Mac.

## 2026-12-06: трансляция на YouTube с телефона

- VacuumTube принимает «Смотреть на ТВ» из приложения YouTube, но окно оставалось в фоне.
  Теперь менеджер раз в 2 с опрашивает MPRIS фоновых приложений, поставленных им на паузу:
  переход Paused → Playing (трансляция началась) — текущее приложение ставится на паузу,
  а это выводится на экран (`[apps] wake_on_play = true`).
- YouTube добавлен в `keep_alive`: если его выгрузить, транслировать будет некуда.
  Если YouTube закрыт совсем, трансляция не найдёт ТВ — его нужно один раз открыть.
- При старте менеджер подхватывает уже открытые приложения по окнам (раньше после
  перезапуска менеджера они не отслеживались).
- Проверено: трансляция из приложения YouTube на iPhone — VacuumTube сам выходит на экран.

## 2026-12-06: Kodi — кнопка «Назад» и PlexKodiConnect

- Раскладка `deploy/kodi/home-tv.xml` (userdata/keymaps): Esc пульта в меню — `Back` (на уровень
  вверх, по умолчанию Kodi уходил в главное меню); при просмотре Esc/Backspace — `Stop`
  (фильм закрывается, а не играет в фоне под меню).
- PlexKodiConnect 3.12.6 (поддерживает Kodi 21) из репозитория автора
  `croneter.github.io/pkc-source/repository.plexkodiconnect.Kodi-Omega.STABLE.zip`
  (скачан с разрешения пользователя; внутри только описание репозитория → GitHub croneter/binary_repo).
  Для установки включены «Неизвестные источники» Kodi. Установка выполнялась через локальный
  JSON-RPC (127.0.0.1:9090) и EventServer (UDP 9777, только локально): `UpdateLocalAddons`,
  `InstallAddon(plugin.video.plexkodiconnect)`; зависимости Kodi подтянул сам.
  В install.sh не автоматизировано (сторонний источник, вход в Plex — вручную).
- PKC просит включить веб-сервер Kodi (кэш обложек; порт 8080 на всех интерфейсах, случайный
  пароль от PKC) — решение за пользователем. Вход в Plex — код на plex.tv/link, вводит пользователь.
- Главное меню Kodi (Estuary): скрыты «Музыка», «Клипы», «ТВ», «Радио», «Игры», «Изображения»
  (`Skin.SetBool(HomeMenuNo…Button)`; хранится в addon_data/skin.estuary, переживает перезапуск).
- Выбраны «пути дополнения» PKC (воспроизведение через сервер Plex, без SMB). Синхронизация
  с Plex прошла: в Kodi появились фильмы и «Вы смотрите» с позициями.
