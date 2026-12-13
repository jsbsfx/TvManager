"use strict";
// Веб-пульт Home TV. Весь текст из сети выводится через textContent; команды — по WebSocket.
(() => {
  const $ = (id) => document.getElementById(id);
  const HDR = { "Content-Type": "application/json", "X-Home-TV": "1" };
  let ws = null, wsDelay = 500, state = { apps: [], audio: {}, foreground: null, manager: false }, paired = false;

  function toast(msg, ms = 2200) {
    const t = $("toast"); t.textContent = msg; t.hidden = false;
    clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), ms);
  }
  async function api(path, body) {
    const r = await fetch(path, body === undefined ? { credentials: "same-origin" }
      : { method: "POST", headers: HDR, body: JSON.stringify(body), credentials: "same-origin" });
    let data = {}; try { data = await r.json(); } catch (e) { /* пусто */ }
    if (!r.ok) throw new Error(data.error || ("HTTP " + r.status));
    return data;
  }

  // ---------- экраны ----------
  const VIEWS = { pair: "pair", remote: "remote", touch: "touchView", apps: "appsView", apk: "apkView", settings: "settingsView" };
  function show(which) {
    for (const [k, id] of Object.entries(VIEWS)) $(id).hidden = k !== which;
    $("btnMenu").hidden = which === "pair";
    document.querySelectorAll(".nav").forEach((b) => b.classList.toggle("active", b.dataset.view === which));
    $("drawer").hidden = true;
    if (which === "settings") loadDevices();
    if (which !== "pair") sessionStorage.setItem("view", which);
    window.scrollTo(0, 0);
  }
  // ---------- установка APK ----------
  function apkStatus(text, err, finished) {
    $("apkMsg").textContent = text;
    $("apkMsg").classList.toggle("err", !!err);
    if (finished) { $("apkProgress").hidden = true; $("btnApk").disabled = !$("apkFile").files.length; }
  }
  $("apkFile").addEventListener("change", () => {
    const f = $("apkFile").files[0];
    $("btnApk").disabled = !f;
    apkStatus(f ? f.name + " — " + (f.size / 1048576).toFixed(1) + " МБ" : "", false, false);
  });
  $("btnApk").addEventListener("click", () => {
    const f = $("apkFile").files[0];
    if (!f) return;
    if (!/\.apk$/i.test(f.name)) { apkStatus("Нужен файл .apk", true, true); return; }
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/apk");
    xhr.setRequestHeader("X-Home-TV", "1");
    xhr.setRequestHeader("Content-Type", "application/vnd.android.package-archive");
    $("btnApk").disabled = true;
    $("apkProgress").hidden = false; $("apkProgress").value = 0;
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) { $("apkProgress").value = Math.round(100 * e.loaded / e.total); apkStatus("Загрузка… " + $("apkProgress").value + "%", false, false); }
    };
    xhr.onload = () => {
      let d = {}; try { d = JSON.parse(xhr.responseText); } catch (e) { /* пусто */ }
      if (xhr.status === 200) apkStatus("Файл на приставке, ставлю… (ход установки — на ТВ и здесь)", false, false);
      else apkStatus(d.error || ("Ошибка " + xhr.status), true, true);
    };
    xhr.onerror = () => apkStatus("Нет связи с приставкой", true, true);
    xhr.send(f);
  });

  async function init() {
    try {
      const s = await api("/api/session");
      paired = s.paired;
      if (paired) { show(sessionStorage.getItem("view") || "remote"); connect(); } else { show("pair"); }
    } catch (e) {
      show("pair"); $("pairMsg").textContent = "Телевизор недоступен";
    }
    const host = location.hostname;
    $("httpsUrl").textContent = "https://" + host + ":8443/";
    if (location.protocol === "https:") $("tlsText").textContent = "Подключение уже защищено (HTTPS).";
    if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});
    $("devName").value = /iPad/.test(navigator.userAgent) ? "iPad" : /iPhone/.test(navigator.userAgent) ? "iPhone" : "Телефон";
  }

  // ---------- сопряжение ----------
  $("btnShowPin").addEventListener("click", async () => {
    $("pairMsg").className = "msg";
    try { await api("/api/pair/start", {}); $("pairMsg").textContent = "Код показан на телевизоре"; $("pin").focus(); }
    catch (e) { $("pairMsg").className = "msg err"; $("pairMsg").textContent = e.message; }
  });
  $("pairForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const pin = $("pin").value.replace(/\D/g, "");
    if (pin.length !== 6) { $("pairMsg").className = "msg err"; $("pairMsg").textContent = "Введите 6 цифр"; return; }
    try {
      await api("/api/pair/confirm", { pin, name: $("devName").value.trim() || "Телефон" });
      $("pin").value = ""; paired = true; show("remote"); connect(); toast("Пульт подключён");
    } catch (e) { $("pairMsg").className = "msg err"; $("pairMsg").textContent = e.message; $("pin").value = ""; }
  });
  $("pin").addEventListener("input", () => { if ($("pin").value.replace(/\D/g, "").length === 6) $("pairForm").requestSubmit(); });

  // ---------- WebSocket ----------
  function connect() {
    if (ws && ws.readyState <= 1) return;
    ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
    ws.onopen = () => { wsDelay = 500; $("offline").hidden = true; };
    ws.onmessage = (ev) => {
      let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
      if (m.type === "state") { state = m; render(); }
      else if (m.type === "error") toast(m.message);
      else if (m.type === "apk") apkStatus(m.message, m.state === "error", m.state !== "working");
      else if (m.type === "ack" && m.cmd === "text") toast("Текст отправлен", 1200);
    };
    ws.onclose = (ev) => {
      $("dot").classList.remove("on");
      if (!paired) return;
      if (ev.code === 4401) { paired = false; show("pair"); $("pairMsg").textContent = "Устройство не подключено"; return; }
      $("offline").hidden = false;
      setTimeout(connect, wsDelay); wsDelay = Math.min(5000, wsDelay * 2);
    };
  }
  function send(obj) {
    if (ws && ws.readyState === 1) { ws.send(JSON.stringify(obj)); return true; }
    toast("Нет связи с телевизором"); return false;
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden && paired) connect(); });

  // ---------- состояние ----------
  const HEX = /^#[0-9a-fA-F]{6}$/;
  function render() {
    $("dot").classList.toggle("on", !!state.manager);
    $("offline").hidden = !!state.manager;
    const fg = state.apps.find((a) => a.id === state.foreground);
    $("now").textContent = fg ? fg.name : "Home TV";
    const a = state.audio || {};
    $("volIcon").setAttribute("href", a.muted ? "#i-mute" : "#i-vol");
    $("volNum").textContent = !a.available ? "" : a.muted ? "выкл" : String(a.volume);

    const box = $("apps"); box.replaceChildren();
    for (const app of state.apps) {
      const b = document.createElement("label");
      b.setAttribute("role", "button");
      const open = ["running", "background", "foreground"].includes(app.state);
      b.className = "app" + (open ? " running" : "") + (app.audio ? " audio" : "") + (app.id === state.foreground ? " fg" : "");
      const ic = document.createElement("div"); ic.className = "ic";
      const c = Array.isArray(app.colors) ? app.colors.filter((x) => HEX.test(x)) : [];
      ic.style.background = c.length >= 2 ? `linear-gradient(135deg, ${c[0]}, ${c[1]})` : (c[0] || "#3a3a44");
      if (app.icon) { const img = document.createElement("img"); img.alt = ""; img.src = "/apps/" + encodeURIComponent(app.id) + "/icon"; ic.append(img); }
      else { const l = document.createElement("b"); l.textContent = (app.name || "?").slice(0, 1); ic.append(l); }
      if (app.audio) {   // из приложения идёт звук
        const ns = "http://www.w3.org/2000/svg";
        const s = document.createElementNS(ns, "svg"); s.setAttribute("class", "i snd"); s.setAttribute("aria-label", "играет звук");
        const u = document.createElementNS(ns, "use"); u.setAttribute("href", "#i-vol"); s.append(u); ic.append(s);
      }
      const name = document.createElement("span"); name.textContent = app.name;
      const sw = document.createElement("input");
      sw.type = "checkbox"; sw.setAttribute("switch", ""); sw.className = "hsw"; sw.tabIndex = -1; sw.disabled = !hapticOn;
      b.append(ic, name, sw); b.classList.add("tap");
      b.addEventListener("click", (e) => { if (e.target.tagName === "INPUT") return; haptic(); if (send({ cmd: "launch", id: app.id })) { toast("Открываю «" + app.name + "»", 1500); show("remote"); } });
      box.append(b);
    }
  }

  // ---------- тактильный отклик ----------
  // Safari не даёт вибрацию из JS. Зато нажатие пальцем по <label> системного переключателя
  // (<input type=checkbox switch>) iOS 18+ сопровождает тактильным щелчком. Поэтому каждая
  // кнопка пульта — такой label со скрытым switch; при выключенной отдаче switch отключён.
  let hapticOn = localStorage.getItem("haptic") !== "0";
  function makeTap(el) {
    const lab = document.createElement("label");
    for (const a of el.attributes) lab.setAttribute(a.name, a.value);
    lab.classList.add("tap");
    lab.setAttribute("role", "button");
    while (el.firstChild) lab.append(el.firstChild);
    const sw = document.createElement("input");
    sw.type = "checkbox"; sw.setAttribute("switch", ""); sw.className = "hsw"; sw.tabIndex = -1;
    sw.setAttribute("aria-hidden", "true"); sw.disabled = !hapticOn;
    lab.append(sw);
    el.replaceWith(lab);
    return lab;
  }
  function applyHaptic() { document.querySelectorAll(".hsw").forEach((x) => (x.disabled = !hapticOn)); }
  function haptic() { if (hapticOn && navigator.vibrate) navigator.vibrate(10); }   // Android
  document.querySelectorAll("#remote [data-key], #remote [data-vol], #btnMute, #touchView [data-key], #btnClickL, #btnClickR").forEach(makeTap);
  $("optHaptic").checked = hapticOn;
  $("optHaptic").addEventListener("change", () => {
    hapticOn = $("optHaptic").checked; localStorage.setItem("haptic", hapticOn ? "1" : "0"); applyHaptic(); haptic();
  });

  // ---------- кнопки с повтором при удержании ----------
  // onHold — удержание: через 1 с подсказка, через 3 с действие (вместо повтора)
  function bindPress(el, action, repeat, onHold) {
    let t1 = 0, t2 = 0, t3 = 0;
    const stop = () => { clearTimeout(t1); clearInterval(t2); clearTimeout(t3); el.classList.remove("pressed"); };
    // Safari даёт тактильный щелчок только из события отпускания (активация пользователем)
    el.addEventListener("pointerdown", (ev) => {
      ev.preventDefault(); el.classList.add("pressed"); haptic(); action();
      if (onHold) {
        t1 = setTimeout(() => { haptic(); toast("Удерживайте, чтобы закрыть приложение", 2000); }, 1000);
        t3 = setTimeout(() => { haptic(); onHold(); }, 3000);
      }
      else if (repeat) t1 = setTimeout(() => (t2 = setInterval(action, 110)), 420);
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach((e) => el.addEventListener(e, stop));
    el.addEventListener("contextmenu", (e) => e.preventDefault());
  }
  document.querySelectorAll("[data-key]").forEach((el) => {
    const key = el.dataset.key;
    const repeat = el.classList.contains("dir") || el.hasAttribute("data-repeat");
    // долгое «Назад» — закрыть приложение на экране
    const hold = key === "back" ? () => { if (send({ cmd: "close" })) toast("Закрываю приложение", 1500); } : null;
    bindPress(el, () => send({ cmd: "key", key }), repeat, hold);
  });
  document.querySelectorAll("[data-vol]").forEach((el) => {
    const delta = parseInt(el.dataset.vol, 10);
    bindPress(el, () => send({ cmd: "volume", delta }), true);
  });
  bindPress($("btnMute"), () => send({ cmd: "mute" }), false);

  // свайпы по кругу крестовины — как на тачпаде пульта Apple TV
  (() => {
    const pad = $("pad"); let sx = 0, sy = 0, moved = false;
    pad.addEventListener("touchstart", (e) => { const t = e.touches[0]; sx = t.clientX; sy = t.clientY; moved = false; }, { passive: true });
    pad.addEventListener("touchmove", (e) => {
      const t = e.touches[0], dx = t.clientX - sx, dy = t.clientY - sy;
      if (Math.max(Math.abs(dx), Math.abs(dy)) < 48) return;
      moved = true; sx = t.clientX; sy = t.clientY; haptic();
      send({ cmd: "key", key: Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "right" : "left") : (dy > 0 ? "down" : "up") });
    }, { passive: true });
  })();

  // ---------- тачпад ----------
  // Движение копится и уходит не чаще ~30 раз в секунду; ускорение — как у трекпада:
  // медленно — точно, быстро — далеко. Касание без движения — клик, двумя пальцами — прокрутка.
  (() => {
    const tp = $("touchpad");
    let lx = 0, ly = 0, ax = 0, ay = 0, sx = 0, sy = 0, t0 = 0, dist = 0, fingers = 0, maxFingers = 0, sAcc = 0, timer = 0;
    const flush = () => {
      timer = 0;
      const dx = Math.max(-400, Math.min(400, Math.round(ax))), dy = Math.max(-400, Math.min(400, Math.round(ay)));
      ax -= dx; ay -= dy;
      if (dx || dy) send({ cmd: "move", dx, dy });
    };
    const center = (e) => {
      let x = 0, y = 0; for (const t of e.touches) { x += t.clientX; y += t.clientY; }
      return [x / e.touches.length, y / e.touches.length];
    };
    tp.addEventListener("touchstart", (e) => {
      e.preventDefault();
      fingers = e.touches.length; maxFingers = Math.max(maxFingers, fingers);
      if (fingers === 1 && e.changedTouches.length === e.touches.length) { t0 = Date.now(); dist = 0; maxFingers = 1; }
      [lx, ly] = center(e); [sx, sy] = [lx, ly]; sAcc = 0;
      tp.classList.add("active");
    }, { passive: false });
    tp.addEventListener("touchmove", (e) => {
      e.preventDefault();
      if (e.touches.length !== fingers) { fingers = e.touches.length; [lx, ly] = center(e); return; }
      const [x, y] = center(e), dx = x - lx, dy = y - ly; lx = x; ly = y;
      dist += Math.hypot(dx, dy);
      if (fingers >= 2) {               // прокрутка: шаг колёсика на каждые ~28 px
        sAcc += dy;
        while (Math.abs(sAcc) >= 28) { const s = sAcc > 0 ? -1 : 1; send({ cmd: "scroll", dy: s }); sAcc += s * 28; }
        return;
      }
      const v = Math.hypot(dx, dy), k = 1.6 + Math.min(v, 40) * 0.09;   // ускорение
      ax += dx * k; ay += dy * k;
      if (!timer) timer = setTimeout(flush, 33);
    }, { passive: false });
    tp.addEventListener("touchend", (e) => {
      e.preventDefault();
      if (e.touches.length) { fingers = e.touches.length; [lx, ly] = center(e); return; }
      tp.classList.remove("active");
      if (dist < 12 && Date.now() - t0 < 300) { haptic(); send({ cmd: "click", button: maxFingers >= 2 ? "right" : "left" }); }
      fingers = 0; maxFingers = 0;
    }, { passive: false });
    tp.addEventListener("touchcancel", () => { tp.classList.remove("active"); fingers = 0; maxFingers = 0; });
  })();
  bindPress($("btnClickL"), () => send({ cmd: "click", button: "left" }), false);
  bindPress($("btnClickR"), () => send({ cmd: "click", button: "right" }), false);

  // ---------- текст ----------
  $("textForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const text = $("text").value;
    if (!text) { send({ cmd: "key", key: "ok" }); return; }
    if (send({ cmd: "text", text: text.slice(0, 256) })) $("text").value = "";
  });

  // ---------- лист «Ещё» ----------
  async function loadDevices() {
    const ul = $("devices"); ul.replaceChildren();
    try {
      const d = await api("/api/devices");
      for (const dev of d.devices) {
        const li = document.createElement("li");
        const info = document.createElement("div");
        const n = document.createElement("div"); n.textContent = dev.name + (dev.id === d.current ? " (это устройство)" : "");
        const s = document.createElement("small"); s.textContent = "с " + new Date(dev.created * 1000).toLocaleDateString("ru-RU");
        info.append(n, s); li.append(info);
        if (dev.id !== d.current) {
          const b = document.createElement("label");
      b.setAttribute("role", "button"); b.textContent = "Отключить";
          b.addEventListener("click", async () => {
            if (!confirm("Отключить «" + dev.name + "»?")) return;
            try { await api("/api/devices/" + encodeURIComponent(dev.id) + "/revoke", {}); loadDevices(); } catch (e) { toast(e.message); }
          });
          li.append(b);
        }
        ul.append(li);
      }
    } catch (e) { toast(e.message); }
  }
  // ---------- боковое меню ----------
  $("btnMenu").addEventListener("click", () => ($("drawer").hidden = false));
  $("drawer").addEventListener("click", (e) => { if (e.target === $("drawer")) $("drawer").hidden = true; });
  document.querySelectorAll(".nav").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
  // свайп от левого края открывает меню
  (() => {
    let x0 = -1, y0 = 0;
    document.addEventListener("touchstart", (e) => { const t = e.touches[0]; x0 = t.clientX < 24 ? t.clientX : -1; y0 = t.clientY; }, { passive: true });
    document.addEventListener("touchmove", (e) => {
      if (x0 < 0 || !paired) return; const t = e.touches[0];
      if (t.clientX - x0 > 60 && Math.abs(t.clientY - y0) < 40) { $("drawer").hidden = false; x0 = -1; }
    }, { passive: true });
  })();
  $("btnSleep").addEventListener("click", () => {
    if (confirm("Перевести телевизор в сон?")) { send({ cmd: "sleep", confirm: true }); show("remote"); }
  });
  $("btnLogout").addEventListener("click", async () => {
    if (!confirm("Отключить это устройство? Для повторного подключения понадобится код с экрана.")) return;
    try { await api("/api/logout", {}); } catch (e) { /* всё равно выходим */ }
    paired = false; if (ws) ws.close(); show("pair");
  });

  init();
})();
