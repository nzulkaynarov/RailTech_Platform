import type { VisibleKey } from "../../entities/setup/steps";

/**
 * Что баннер настройки показывал в прошлый раз (SETUP-BANNER-1): по нему место баннера решается до первого показа экрана,
 * а молчащий источник не уменьшает счёт — остаётся последнее известное число. Запоминается в браузере по id сотрудника
 * (`localStorage`, как «Скрыть до завтра»): это удобство одного браузера, а не данные.
 */
const PREFIX = "rt-pf-setup-banner-last:";
const inMemory = new Map<string, SetupSnapshot>();

export interface SetupCount {
  done: number;
  total: number;
}

export interface SetupSnapshot {
  /** Последний полный счёт; `null` — его ещё не было */
  count: SetupCount | null;
  /** Следующий шаг этого сотрудника; `null` — делать ему нечего, баннера нет */
  next: VisibleKey | null;
  /** Своей компании нет, а создать её сотрудник может */
  company: boolean;
  /** Нет реквизитов для счетов, а ввести их сотрудник может */
  bank: boolean;
}

export function readSnapshot(userId: string): SetupSnapshot | null {
  try {
    const raw = window.localStorage.getItem(PREFIX + userId);
    return raw === null ? null : (JSON.parse(raw) as SetupSnapshot);
  } catch {
    return inMemory.get(userId) ?? null;
  }
}

export function writeSnapshot(userId: string, snapshot: SetupSnapshot): void {
  inMemory.set(userId, snapshot);
  try {
    window.localStorage.setItem(PREFIX + userId, JSON.stringify(snapshot));
  } catch {
    // Остаётся копия в памяти.
  }
}
