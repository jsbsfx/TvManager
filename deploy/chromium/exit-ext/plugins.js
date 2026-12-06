// Мир страницы Lampa, до её загрузки: убирает из списка плагинов Lampa
// (localStorage «plugins») плагины, которые Home TV ставил раньше и которые больше не нужны.
(function () {
  var REMOVE = ["http://nb557.surge.sh/online_mod.js"];
  try {
    var list = JSON.parse(localStorage.getItem("plugins") || "[]");
    if (!Array.isArray(list)) return;
    var kept = list.filter(function (p) { return !(p && REMOVE.indexOf(p.url) >= 0); });
    if (kept.length !== list.length) localStorage.setItem("plugins", JSON.stringify(kept));
  } catch (e) { /* повреждённый список — Lampa разберётся сама */ }
})();
