// Мир страницы Lampa, до её загрузки: плагины Home TV в списке плагинов Lampa
// (localStorage «plugins», формат Lampa). Добавляются один раз — если пользователь
// выключит плагин в настройках Lampa, запись остаётся выключенной.
(function () {
  var WANT = [
    { url: "http://nb557.surge.sh/online_mod.js", name: "Онлайн (online_mod)" }
  ];
  try {
    var list = JSON.parse(localStorage.getItem("plugins") || "[]");
    if (!Array.isArray(list)) list = [];
    var have = {};
    list.forEach(function (p) { if (p && p.url) have[p.url] = true; });
    var changed = false;
    WANT.forEach(function (w) {
      if (!have[w.url]) { list.push({ author: "", url: w.url, name: w.name, status: 1 }); changed = true; }
    });
    if (changed) localStorage.setItem("plugins", JSON.stringify(list));
  } catch (e) { /* повреждённый список — Lampa разберётся сама */ }
})();
