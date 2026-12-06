// Мир страницы. В браузерной версии Lampa выход ничего не закрывает, поэтому ловим его
// и сообщаем расширению (bridge.js → sw.js закрывает окно):
//  1) Lampa.Activity.out() — пункт меню «Выход» (плагин «Выход в меню»);
//  2) ядро: «Назад» на главном → «Выйти? Да» → close() проверяет платформы строго
//     в порядке apple_tv, tizen, webos, android, orsay, netcast, noname — ловим эту
//     последовательность вызовов Lampa.Platform.is() в одном синхронном проходе.
(function () {
  var EXIT_SEQ = ["apple_tv", "tizen", "webos", "android", "orsay", "netcast", "noname"];
  var calls = [];
  var flushScheduled = false;
  var sent = false;

  function exit() {
    if (sent) return;
    sent = true;
    window.postMessage({ homeTv: "exit" }, window.location.origin);
  }

  function wrap() {
    var L = window.Lampa;
    if (!L) return;
    if (L.Activity && typeof L.Activity.out === "function" && !L.Activity.out.__homeTv) {
      var out = L.Activity.out;
      L.Activity.out = function () {
        var r = out.apply(this, arguments);
        exit();
        return r;
      };
      L.Activity.out.__homeTv = true;
    }
    if (L.Platform && typeof L.Platform.is === "function" && !L.Platform.is.__homeTv) {
      var is = L.Platform.is;
      L.Platform.is = function (name) {
        calls.push(name);
        if (calls.length > EXIT_SEQ.length) calls.shift();
        if (!flushScheduled) {
          flushScheduled = true;
          Promise.resolve().then(function () { calls = []; flushScheduled = false; });
        }
        if (calls.length === EXIT_SEQ.length && calls.every(function (c, i) { return c === EXIT_SEQ[i]; })) {
          exit();
        }
        return is.apply(this, arguments);
      };
      L.Platform.is.__homeTv = true;
    }
  }

  // Lampa может пересоздать объекты при инициализации — проверяем обёртки постоянно (дёшево).
  setInterval(wrap, 1000);
  wrap();
})();
