/**
 * Подсказки правила «не выше своего уровня» для MSW (ADR-0033 п. 6, ACCESS-GRANT-LIMIT-UI): кого читающий не может менять и
 * какие наборы не может выдать. В демо-данных владелец платформы — всё доступно (подсказок нет); сценарий невладельца (снимки,
 * e2e) задаёт списки в `localStorage` под ключом `rt-pf-mock-limits`: `{ "cannotManage": ["u-…"], "cannotGrant": ["3"] }`.
 */
const KEY = "rt-pf-mock-limits";

interface Limits {
  cannotManage: string[];
  cannotGrant: string[];
}

export function readLimits(): Limits {
  try {
    const raw = window.localStorage.getItem(KEY);
    return raw
      ? { cannotManage: [], cannotGrant: [], ...(JSON.parse(raw) as Partial<Limits>) }
      : { cannotManage: [], cannotGrant: [] };
  } catch {
    return { cannotManage: [], cannotGrant: [] };
  }
}
