import { HttpResponse, http } from "msw";

import { allows } from "../app/rbac.generated";
import type {
  Dictionary,
  DictionaryItem,
  Employee,
  PositionAddIn,
  PositionLinkIn,
} from "../shared/api/generated/model";
import { type MockEmployee, readEmployees, writeEmployees } from "./fixtures/employees";
import { readLimits } from "./fixtures/limits";
import { buildMe, readSession } from "./mockSession";

/**
 * Моки должностей сотрудников (DM-POSITIONS-1, PTY-15): справочник ERP на общем ресурсе `/dictionaries/staff-positions`
 * и очередь «не из справочника» `/admin/staff-positions/unlisted…`. Очередь собирается из сотрудников мока (как BFF —
 * из сводки CRM): текст без кода, одинаковые без учёта регистра и крайних пробелов — одна строка. Привязка пропускает
 * сотрудников выше уровня (`rt-pf-mock-limits`) и называет их числом. Справочник — в `localStorage`; значения вымышленные.
 */
const KEY = "rt-pf-mock-staff-positions";
export const STAFF_POSITIONS = "staff-positions";

interface Row {
  code: string;
  name: { ru: string; uz: string; en: string };
  active: boolean;
  position: number;
}

const SEED: readonly Row[] = [
  {
    code: "project_engineer",
    name: { ru: "Инженер по проектам", uz: "Loyiha muhandisi", en: "Project engineer" },
    active: true,
    position: 10,
  },
  {
    code: "sales_manager",
    name: { ru: "Менеджер по продажам", uz: "Savdo menejeri", en: "Sales manager" },
    active: true,
    position: 20,
  },
  {
    code: "driver",
    name: { ru: "Водитель", uz: "", en: "Driver" },
    active: false,
    position: 30,
  },
];

let memory: Row[] | null = null;

export function readPositions(): Row[] {
  try {
    const raw = window.localStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as Row[]) : SEED.map((row) => ({ ...row }));
  } catch {
    memory ??= SEED.map((row) => ({ ...row }));
    return memory;
  }
}

function writePositions(rows: Row[]): void {
  memory = rows;
  try {
    window.localStorage.setItem(KEY, JSON.stringify(rows));
  } catch {
    // Остаётся копия в памяти.
  }
}

/** Пустой справочник — для проверки состояния «справочник пуст». */
export function resetPositions(rows: Row[] = []): void {
  writePositions(rows);
}

export const STAFF_POSITIONS_DICTIONARY: Dictionary = {
  kind: STAFF_POSITIONS,
  owner: "erp",
  area: "calc",
  codes: "given",
  closed: false,
  no_delete: true,
  name: { ru: "Должности", uz: "Lavozimlar", en: "Positions" },
  attrs: [],
};

const CODE = /^[a-z][a-z0-9_-]*$/;

function failure(status: number, code: string, message: string, details?: Record<string, unknown>) {
  return HttpResponse.json(
    { code, message, source: "erp", ...(details ? { details } : {}) },
    { status },
  );
}

function who() {
  const session = readSession();
  const me = session ? buildMe(session) : null;
  const r = me?.resources ?? {};
  return {
    signedIn: Boolean(me),
    read: allows(r, "company.settings", "read") || allows(r, "admin", "read"),
    write: allows(r, "company.settings", "full") || allows(r, "admin", "full"),
    adminRead: allows(r, "admin", "read"),
    adminFull: allows(r, "admin", "full"),
  };
}

const present = (row: Row): DictionaryItem => ({
  code: row.code,
  name: row.name,
  attrs: {},
  active: row.active,
  position: row.position,
  used: null,
  source: null,
});

const norm = (text: string | undefined) => (text ?? "").split(/\s+/).join(" ").trim().toLowerCase();

/** Названия выбранной должности в карточке сотрудника: `position` — русское как снимок, как в CRM. */
export function positionFields(
  code: string | undefined,
): Pick<Employee, "position" | "position_code" | "position_names"> | null {
  if (!code) return null;
  const row = readPositions().find((r) => r.code === code);
  return row ? { position: row.name.ru, position_code: row.code, position_names: row.name } : null;
}

/** Применить выбор должности к сотруднику: пустой код снимает выбор, прежняя строка остаётся. */
export function withPosition(employee: MockEmployee, code: string | undefined): MockEmployee {
  if (code === undefined) return employee;
  if (code === "") {
    const rest = { ...employee };
    delete rest.position_code;
    delete rest.position_names;
    return rest;
  }
  const fields = positionFields(code);
  return fields ? { ...employee, ...fields } : employee;
}

const RU: Record<string, string> = {
  а: "a", б: "b", в: "v", г: "g", д: "d", е: "e", ё: "e", ж: "zh", з: "z", и: "i", й: "y",
  к: "k", л: "l", м: "m", н: "n", о: "o", п: "p", р: "r", с: "s", т: "t", у: "u", ф: "f",
  х: "kh", ц: "ts", ч: "ch", ш: "sh", щ: "shch", ъ: "", ы: "y", ь: "", э: "e", ю: "yu", я: "ya",
}; // prettier-ignore

function suggest(text: string, taken: string[]): string {
  const latin = text
    .toLowerCase()
    .split("")
    .map((ch) => RU[ch] ?? ch)
    .join("");
  let base = latin.replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "position";
  if (!/^[a-z]/.test(base)) base = `position_${base}`;
  base = base.slice(0, 50);
  let code = base;
  for (let n = 2; taken.includes(code); n += 1) code = `${base.slice(0, 46)}_${String(n)}`;
  return code;
}

function unlisted(): { text: string; count: number }[] {
  const groups = new Map<string, { text: string; count: number }>();
  for (const e of readEmployees()) {
    if (e.position_code || !e.position?.trim() || e.is_service) continue;
    const key = norm(e.position);
    const group = groups.get(key) ?? { text: e.position.split(/\s+/).join(" ").trim(), count: 0 };
    group.count += 1;
    groups.set(key, group);
  }
  return [...groups.values()].sort((a, b) => b.count - a.count || a.text.localeCompare(b.text));
}

function bind(text: string, code: string) {
  const row = readPositions().find((r) => r.code === code);
  if (!row) return null;
  const limits = readLimits().cannotManage;
  let bound = 0;
  let skipped = 0;
  const next = readEmployees().map((e) => {
    if (e.position_code || norm(e.position) !== norm(text)) return e;
    if (limits.includes(e.id)) {
      skipped += 1;
      return e;
    }
    bound += 1;
    return { ...e, ...positionFields(code) };
  });
  writeEmployees(next);
  return { bound, skipped };
}

export const staffPositionHandlers = [
  http.get(`*/dictionaries/${STAFF_POSITIONS}`, ({ request }) => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.read) return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.");
    const all = new URL(request.url).searchParams.get("include_hidden") === "true";
    const rows = [...readPositions()].sort((a, b) => a.position - b.position);
    return HttpResponse.json({ items: rows.filter((r) => all || r.active).map(present) });
  }),
  http.post(`*/dictionaries/${STAFF_POSITIONS}`, async ({ request }) => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.write)
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.");
    const body = (await request.json()) as {
      code?: string;
      name: { ru: string; uz?: string; en?: string };
    };
    const code = (body.code ?? "").trim();
    if (!CODE.test(code) || code.length > 50 || !body.name.ru.trim()) {
      return failure(422, "VALIDATION_FAILED", "Проверьте поля значения.", {
        fields: { code: "invalid" },
      });
    }
    const rows = readPositions();
    if (rows.some((r) => r.code === code)) {
      return failure(409, "CONFLICT", "Такой код уже есть.", { reason: "code_taken" });
    }
    const row: Row = {
      code,
      name: { ru: body.name.ru.trim(), uz: body.name.uz ?? "", en: body.name.en ?? "" },
      active: true,
      position: Math.max(0, ...rows.map((r) => r.position)) + 10,
    };
    writePositions([...rows, row]);
    return HttpResponse.json(present(row), { status: 201 });
  }),
  http.patch(`*/dictionaries/${STAFF_POSITIONS}/:code`, async ({ params, request }) => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.write)
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.");
    const body = (await request.json()) as {
      name?: { ru?: string; uz?: string; en?: string };
      active?: boolean;
    };
    const rows = readPositions();
    const row = rows.find((r) => r.code === params["code"]);
    if (!row) return failure(404, "NOT_FOUND", "Такого значения в справочнике нет.");
    // Код не меняется: тело его не несёт, а присланный игнорируется
    if (body.name?.ru !== undefined) row.name.ru = body.name.ru;
    if (body.name?.uz !== undefined) row.name.uz = body.name.uz;
    if (body.name?.en !== undefined) row.name.en = body.name.en;
    if (typeof body.active === "boolean") row.active = body.active;
    writePositions(rows);
    return HttpResponse.json(present(row));
  }),
  http.delete(`*/dictionaries/${STAFF_POSITIONS}/:code`, () => {
    const user = who();
    if (!user.write)
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.");
    return failure(409, "CONFLICT", "Значение уже используется — его можно только скрыть.", {
      reason: "value_in_use",
    });
  }),
  http.get("*/admin/staff-positions/unlisted", () => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.adminRead)
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.");
    const taken = readPositions().map((r) => r.code);
    const items = unlisted().map((row) => {
      const suggested_code = suggest(row.text, taken);
      taken.push(suggested_code);
      return { ...row, suggested_code };
    });
    return HttpResponse.json({ items });
  }),
  http.post("*/admin/staff-positions/unlisted/add", async ({ request }) => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.adminFull)
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.");
    const body = (await request.json()) as PositionAddIn;
    const rows = readPositions();
    if (rows.some((r) => r.code === body.code)) {
      return failure(409, "CONFLICT", "Такой код уже есть.", { reason: "code_taken" });
    }
    const key = (text: string) =>
      text.toLowerCase().replaceAll("ё", "е").split(/\s+/).join(" ").trim();
    if (rows.some((r) => key(r.name.ru) === key(body.text))) {
      return failure(409, "CONFLICT", "Такое название уже есть.", { reason: "name_taken" });
    }
    writePositions([
      ...rows,
      {
        code: body.code,
        name: { ru: body.text.split(/\s+/).join(" ").trim(), uz: "", en: "" },
        active: true,
        position: Math.max(0, ...rows.map((r) => r.position)) + 10,
      },
    ]);
    return HttpResponse.json(bind(body.text, body.code));
  }),
  http.post("*/admin/staff-positions/unlisted/link", async ({ request }) => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.adminFull)
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.");
    const body = (await request.json()) as PositionLinkIn;
    const result = bind(body.text, body.code);
    if (!result) {
      return failure(422, "VALIDATION_FAILED", "Такой должности нет.", {
        reason: "position_unknown",
        fields: ["code"],
      });
    }
    return HttpResponse.json(result);
  }),
];
