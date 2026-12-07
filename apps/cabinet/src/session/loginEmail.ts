/**
 * Адрес, на который клиент последний раз просил ссылку входа: страница «Ссылка не действует» подставляет его в поле,
 * чтобы новая ссылка уходила одним нажатием. Лежит в localStorage (письмо открывается в новой вкладке),
 * снимается после входа. Недоступное хранилище — не ошибка: поле просто пустое.
 */
const KEY = 'cabinet.loginEmail';

export function rememberLoginEmail(email: string): void {
  try {
    window.localStorage.setItem(KEY, email);
  } catch {
    // Хранилище закрыто — адрес клиент введёт сам.
  }
}

export function recallLoginEmail(): string {
  try {
    return window.localStorage.getItem(KEY) ?? '';
  } catch {
    return '';
  }
}

export function forgetLoginEmail(): void {
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    // Нечего снимать.
  }
}
