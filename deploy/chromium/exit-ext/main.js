// Мир страницы: оборачиваем Lampa.Activity.out() — его вызывает пункт меню «Выход».
// В браузерной версии Lampa после него ничего не происходит, поэтому сообщаем расширению.
(function () {
  var tries = 0;
  var timer = setInterval(function () {
    var L = window.Lampa;
    if (L && L.Activity && typeof L.Activity.out === "function") {
      if (!L.Activity.__homeTvExit) {
        var orig = L.Activity.out;
        L.Activity.out = function () {
          var result = orig.apply(this, arguments);
          window.postMessage({ homeTv: "exit" }, window.location.origin);
          return result;
        };
        L.Activity.__homeTvExit = true;
      }
      clearInterval(timer);
    } else if (++tries > 240) {
      clearInterval(timer); // не Lampa — ничего не делаем
    }
  }, 500);
})();
