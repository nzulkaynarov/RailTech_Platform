import type { TFunction } from "i18next";

import type { ImportView } from "../../../shared/api/generated/model";

export const VIEWS: readonly ImportView[] = [
  "all",
  "waiting",
  "mine_waiting",
  "mine",
  "partners",
  "unread",
];
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function viewOf(value: string | null): ImportView {
  return VIEWS.find((view) => view === value) ?? "all";
}

/** Импорт в окне проверки: идентификатор из `?review=` */
export function reviewIdOf(value: string | null): string | null {
  return value !== null && UUID.test(value) ? value : null;
}

/** Открытый в панели импорт: идентификатор из `?import=`; `new` — окно «Импорт», не идентификатор. */
export function importIdOf(value: string | null): string | null {
  return value !== null && UUID.test(value) ? value : null;
}

/** Тип словами: один список `types` для колонки «Тип» и «Откуда»; кода, которого в списке нет, — «Другой тип», не ключ. */
export function typeLabel(t: TFunction, code: string | null): string {
  if (!code) return "—";
  return t(`types.${code}`, { defaultValue: "" }) || t("types.other");
}
