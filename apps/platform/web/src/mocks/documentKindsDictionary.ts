import { HttpResponse, http } from "msw";

import { allows } from "../app/rbac.generated";
import type { DictionaryOrderIn } from "../shared/api/generated/model";
import { DOCUMENT_KINDS, type KindRow, presentKind, readKinds, writeKinds } from "./documentKinds";
import { readErpCatalog } from "./fixtures/erpCatalog";
import { buildMe, readSession } from "./mockSession";

/** Справочник «Виды документов товара» на общем ресурсе `/dictionaries/document-kinds` (CATALOG-CARD-STD). */
const CODE = /^[a-z0-9_-]{1,32}$/;
const norm = (text: string) => text.split(/\s+/).join(" ").trim().toLowerCase();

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
  };
}

const denied = () => failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.");
const used = (code: string) => readErpCatalog().docs.some((d) => d.doc.kind === code);

interface Body {
  code?: string;
  name?: { ru?: string; uz?: string; en?: string };
  attrs?: { has_validity?: boolean; client_visible_default?: boolean };
  active?: boolean;
}

function apply(row: KindRow, body: Body): void {
  if (body.name?.ru !== undefined) row.name.ru = body.name.ru.trim();
  if (body.name?.uz !== undefined) row.name.uz = body.name.uz.trim();
  if (body.name?.en !== undefined) row.name.en = body.name.en.trim();
  if (typeof body.attrs?.has_validity === "boolean") row.has_validity = body.attrs.has_validity;
  if (typeof body.attrs?.client_visible_default === "boolean") {
    row.client_visible_default = body.attrs.client_visible_default;
  }
  if (typeof body.active === "boolean") row.active = body.active;
}

export const documentKindHandlers = [
  http.get(`*/dictionaries/${DOCUMENT_KINDS}`, ({ request }) => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.read) return denied();
    const all = new URL(request.url).searchParams.get("include_hidden") === "true";
    const rows = [...readKinds()].sort((a, b) => a.position - b.position);
    return HttpResponse.json({ items: rows.filter((r) => all || r.active).map(presentKind) });
  }),
  http.post(`*/dictionaries/${DOCUMENT_KINDS}`, async ({ request }) => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.write) return denied();
    const body = (await request.json()) as Body;
    const code = (body.code ?? "").trim();
    if (!CODE.test(code)) {
      return failure(422, "VALIDATION_FAILED", "Проверьте поля значения.", {
        fields: { code: code ? "invalid" : "required" },
      });
    }
    if (!body.name?.ru?.trim()) {
      return failure(422, "VALIDATION_FAILED", "Проверьте поля значения.", {
        fields: { "name.ru": "required" },
      });
    }
    const rows = readKinds();
    if (rows.some((r) => r.code === code)) {
      return failure(409, "CONFLICT", "Такой код уже есть.", {
        reason: "code_taken",
        fields: ["code"],
      });
    }
    if (rows.some((r) => norm(r.name.ru) === norm(body.name?.ru ?? ""))) {
      return failure(409, "CONFLICT", "Такое название уже есть.", {
        reason: "name_taken",
        fields: ["name"],
      });
    }
    const row: KindRow = {
      code,
      name: { ru: "", uz: "", en: "" },
      has_validity: false,
      client_visible_default: false,
      active: true,
      position: Math.max(0, ...rows.map((r) => r.position)) + 10,
    };
    apply(row, body);
    writeKinds([...rows, row]);
    return HttpResponse.json(presentKind(row), { status: 201 });
  }),
  http.put(`*/dictionaries/${DOCUMENT_KINDS}/order`, async ({ request }) => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.write) return denied();
    const body = (await request.json()) as DictionaryOrderIn;
    const rows = readKinds();
    body.codes.forEach((code, index) => {
      const row = rows.find((r) => r.code === code);
      if (row) row.position = (index + 1) * 10;
    });
    writeKinds(rows);
    const sorted = [...rows].sort((a, b) => a.position - b.position);
    return HttpResponse.json({ items: sorted.map(presentKind) });
  }),
  http.patch(`*/dictionaries/${DOCUMENT_KINDS}/:code`, async ({ params, request }) => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.write) return denied();
    const rows = readKinds();
    const row = rows.find((r) => r.code === params["code"]);
    if (!row) return failure(404, "NOT_FOUND", "Такого значения в справочнике нет.");
    // Код не меняется: тело его не несёт, а присланный игнорируется
    apply(row, (await request.json()) as Body);
    writeKinds(rows);
    return HttpResponse.json(presentKind(row));
  }),
  http.delete(`*/dictionaries/${DOCUMENT_KINDS}/:code`, ({ params }) => {
    const user = who();
    if (!user.signedIn) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    if (!user.write) return denied();
    const code = String(params["code"]);
    if (used(code)) {
      return failure(409, "CONFLICT", "Значение уже используется — его можно только скрыть.", {
        reason: "value_in_use",
      });
    }
    writeKinds(readKinds().filter((r) => r.code !== code));
    return new HttpResponse(null, { status: 204 });
  }),
];
