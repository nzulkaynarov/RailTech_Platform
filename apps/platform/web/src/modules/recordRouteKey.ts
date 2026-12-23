import { matchSection } from "./registry";

/** Разделы, где номер в адресе выбирает строку списка с боковым окном: список остаётся, окно получает свой `key` на месте. */
const SELECTS_IN_LIST: ReadonlySet<string> = new Set(["crm.clients", "admin.tickets"]);

/**
 * Ключ экрана по адресу записи (RECORD-KEY-1): `/раздел/:номер` — новый экран для каждого номера, и набранное на одной
 * записи не переезжает на другую. Вкладка, `?panel`, фильтры и прочий query ключ не меняют, повторная загрузка той же
 * записи — тоже. Карточка, выбранная query-параметром (`?lead=`, `?item=`), получает `key` на месте вызова — это
 * проверяет `test/recordKeys.test.ts`.
 */
export function recordRouteKey(pathname: string, search: string): string {
  const match = matchSection(pathname, search);
  if (!match?.objectId) return "";
  const section = `${match.module.code}.${match.section.key}`;
  return SELECTS_IN_LIST.has(section) ? "" : `${section}/${match.objectId}`;
}
