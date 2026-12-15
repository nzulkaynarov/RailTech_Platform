/**
 * Подсказки правила «не выше своего уровня» для MSW (ADR-0033 п. 6, ACCESS-GRANT-LIMIT-UI): кого читающий не может менять и
 * какие наборы не может выдать. В демо-данных владелец платформы — всё доступно (подсказок нет); сценарий невладельца (снимки,
 * e2e) задаёт списки в `localStorage` под ключом `rt-pf-mock-limits`: `{ "cannotManage": ["u-…"], "cannotGrant": ["3"], "cannotEdit": ["4"] }`
 * (`capMax` — потолок строк возможностей читающего; `cannotEdit` — наборы, которые держит сотрудник выше уровня или которые сами выше него: менять их нельзя;
 * `readerResources` — читающий не владелец с этими уровнями: выбор значений выше них в «Роли и права» затенён).
 */
const KEY = "rt-pf-mock-limits";

interface Limits {
  cannotManage: string[];
  cannotGrant: string[];
  cannotEdit: string[];
  /** Собственные уровни читающего-невладельца (`Me.resources`) и без роли «Администратор»; нет — читает владелец */
  readerResources?: Record<string, string>;
  /** Строки возможностей, которые читающий-невладелец выдаёт не выше этого уровня (`max_level`): `{ "payments": "view" }` */
  capMax?: Record<string, "none" | "view" | "work" | "decide">;
  /** Сотрудники без личной строки прав (ACCESS-PERSON-ROW): карточка отдаёт `version` 0, первая запись заводит строку */
  noPersonalRow?: string[];
  /** Сотрудники, строку которым лениво завести нельзя (`admin` или `erp_roles`): карточка без версии, с `access_refusal` */
  accessRefusal?: Record<string, "admin" | "erp_roles">;
}

export function readLimits(): Limits {
  try {
    const raw = window.localStorage.getItem(KEY);
    return raw
      ? {
          cannotManage: [],
          cannotGrant: [],
          cannotEdit: [],
          ...(JSON.parse(raw) as Partial<Limits>),
        }
      : { cannotManage: [], cannotGrant: [], cannotEdit: [] };
  } catch {
    return { cannotManage: [], cannotGrant: [], cannotEdit: [] };
  }
}
