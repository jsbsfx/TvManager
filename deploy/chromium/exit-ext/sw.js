// Закрывает окно вкладки, приславшей сигнал. Последнее окно — Chromium завершается,
// TV Manager видит выход приложения и показывает лаунчер.
chrome.runtime.onMessage.addListener(function (msg, sender) {
  if (msg && msg.homeTv === "exit" && sender.tab) {
    chrome.windows.remove(sender.tab.windowId);
  }
});
