// Изолированный мир: принимает сигнал только от своей же страницы и передаёт фоновому скрипту.
window.addEventListener("message", function (e) {
  if (e.source === window && e.data && e.data.homeTv === "exit") {
    chrome.runtime.sendMessage({ homeTv: "exit" });
  }
});
