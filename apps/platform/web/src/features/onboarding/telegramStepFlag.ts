const KEY = "rt-pf-tg-step-done";

/** Шаг «Привяжите Telegram» уже закрыт в этом сеансе браузера. Без идентификатора человека: флаг снимается при входе и выходе. */
export function telegramStepClosed(): boolean {
  try {
    return window.sessionStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}
export function closeTelegramStep(): void {
  try {
    window.sessionStorage.setItem(KEY, "1");
  } catch {
    // Без хранилища шаг закрыт до перезагрузки страницы.
  }
}
export function resetTelegramStep(): void {
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    // нечего снимать
  }
}
