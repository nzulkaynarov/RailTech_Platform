import { HttpResponse, http } from "msw";

import type {
  CounterpartyRoleState,
  SupplierCabinetAccess,
  SupplierCabinetContact,
  SupplierCabinetCrmClient,
  SupplierCabinetRelationship,
} from "../shared/api/generated/model";
import { buildMe, readSession } from "./mockSession";

/**
 * Моки блока «Доступ в кабинет» карточки партнёра (PART-1, ADR-0022). Права — как в BFF: раздел `erp.stock` (чтение —
 * `read`, изменения — `full`); отказы и коды причин — те же, что у ERP. Состояние держит само: контакты и отношение
 * «партнёр» по партнёру; письмо «уходит» только в виде отметки о приглашении (ссылки и кода в ответах нет).
 */
const ALLOWED = ["my_products", "catalog_requests"] as const;
const DEFAULT_MODULES = ["my_products"] as const;
type Module = (typeof ALLOWED)[number];
const MODULE_SET = new Set<string>(ALLOWED);
const MOCK_NOW = "2026-11-04T10:00:00+05:00";

interface Entry {
  name: string;
  relationship: SupplierCabinetRelationship | null;
  contacts: SupplierCabinetContact[];
  /** Клиентская роль компании (тип CLIENT): роли складываются. */
  client: boolean;
  /** Клиент партнёра в CRM (PART-CRM): приглашение просит CRM его завести. */
  crm: SupplierCabinetCrmClient;
}

function seed(): Record<string, Entry> {
  return {
    "1": {
      name: "ООО «Поставщик Север»",
      relationship: null,
      client: false,
      crm: { status: "none", crm_client_id: null },
      contacts: [
        {
          id: "501",
          name: "Азиз Тошматов",
          email: "aziz@sever-supply.example",
          phone: "+998 90 000 00 01",
          language: "uz",
          can_act: false,
          invited_at: null,
          last_login_at: null,
          invite_mail: null,
        },
      ],
    },
    "2": {
      name: "АО «Южный Металл»",
      client: true,
      crm: { status: "linked", crm_client_id: "58" },
      relationship: {
        role: "partner",
        kind: "manufacturer",
        modules: ["my_products"],
        catalog_price_visibility: "",
        status: "active",
        contract_number: "ПД-2026/02",
        contract_date: "2026-10-30",
        invited_at: "2026-10-30T09:00:00+05:00",
        activated_at: "2026-10-30T11:20:00+05:00",
        suspended_at: null,
        responsible: { id: "7", name: "Снабженец Демо" },
        invited_by: { id: "7", name: "Снабженец Демо" },
      },
      contacts: [
        {
          id: "502",
          name: "Малика Юсупова",
          email: "malika@yuzhny-metall.example",
          phone: "",
          language: "ru",
          can_act: true,
          invited_at: "2026-10-30T09:00:00+05:00",
          last_login_at: "2026-11-03T08:15:00+05:00",
          invite_mail: null,
        },
      ],
    },
    // Приглашён, но клиент CRM с такими реквизитами уже привязан к другой компании (PART-CRM): конфликт
    "3": {
      name: "ИП «Восточный склад»",
      client: false,
      crm: { status: "conflict", crm_client_id: "88" },
      relationship: {
        role: "partner",
        kind: "supplier",
        modules: ["my_products", "catalog_requests"],
        catalog_price_visibility: "",
        status: "invited",
        contract_number: "ПД-2026/03",
        contract_date: "2026-11-04",
        invited_at: "2026-11-04T09:00:00+05:00",
        activated_at: null,
        suspended_at: null,
        responsible: { id: "7", name: "Снабженец Демо" },
        invited_by: { id: "7", name: "Снабженец Демо" },
      },
      contacts: [
        {
          id: "503",
          name: "Камола Рашидова",
          email: "kamola@vostok-sklad.example",
          phone: "",
          language: "ru",
          can_act: true,
          invited_at: "2026-11-04T09:00:00+05:00",
          last_login_at: null,
          invite_mail: { state: "failed", reason: "smtp_not_configured" },
        },
      ],
    },
  };
}

let state = seed();
let nextContact = 600;

/** Договорённость о ценах партнёра в каталоге (PART-3) — читает мок номенклатуры для «Цена в каталоге». */
/** Кого можно назначить ответственным за поставщика: активные сотрудники своей компании */
const RESPONSIBLE_OPTIONS = [
  { id: "7", name: "Снабженец Демо" },
  { id: "8", name: "Менеджер Демо" },
];

export function partnerPriceVisibility(
  supplierId: string,
): SupplierCabinetRelationship["catalog_price_visibility"] {
  return state[supplierId]?.relationship?.catalog_price_visibility ?? "";
}

/**
 * Роль «партнёр» в карточке контрагента (`role_states` ERP): «приглашён» — только пока письмо-приглашение не отвергнуто
 * или человек вошёл; не ушло — `invite_unsent` (тот же факт, что тег блока «Доступ в кабинет»).
 */
export function partnerRoleStates(supplierId: string): CounterpartyRoleState[] {
  const entry = state[supplierId];
  const rel = entry?.relationship;
  if (!entry || !rel) return [];
  const waiting = entry.contacts.filter((c) => c.invited_at && !c.last_login_at);
  const unsent =
    rel.status === "invited" &&
    waiting.length > 0 &&
    waiting.every((c) => c.invite_mail?.state === "failed");
  return [
    { role: "partner", state: unsent ? "invite_unsent" : rel.status, kind: rel.kind || null },
  ];
}

export function resetSupplierAccess(): void {
  state = seed();
  nextContact = 600;
}

const failure = (status: number, code: string, message: string, reason?: string, field?: string) =>
  HttpResponse.json(
    {
      code,
      message,
      source: "erp",
      ...(reason ? { details: { reason, ...(field ? { fields: [field] } : {}) } } : {}),
    },
    { status },
  );

interface Caller {
  name: string;
  full: boolean;
  /** Запись по клиентам CRM: ею же приглашают контакт партнёра (INVITE-PATH). */
  clientsWrite: boolean;
}

function guard(need: "read" | "full", orClientsWrite = false): Caller | Response {
  const session = readSession();
  if (!session) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
  const me = buildMe(session);
  const level = me?.resources["erp.stock"];
  const clientsWrite = me?.resources["crm.clients"] === "full";
  if (!me || !level || (need === "full" && level !== "full" && !(orClientsWrite && clientsWrite))) {
    return HttpResponse.json(
      {
        code: "FORBIDDEN",
        message: "Раздел или действие не положены вашей роли.",
        source: "bff",
        details: { resource: "erp.stock", need },
      },
      { status: 403 },
    );
  }
  return { name: me.name, full: level === "full", clientsWrite };
}

const isResponse = (value: Caller | Response): value is Response => value instanceof Response;

function view(
  id: string,
  entry: Entry,
  canManage = true,
  canInvite = canManage,
): SupplierCabinetAccess {
  const relationship = entry.relationship;
  const open = relationship !== null && relationship.status !== "suspended";
  const roles = [
    ...(entry.client ? (["client"] as const) : []),
    ...(open ? (["partner"] as const) : []),
  ];
  const lastLogin = entry.contacts
    .map((c) => c.last_login_at)
    .filter((v): v is string => Boolean(v));
  return {
    company_id: id,
    company_name: entry.name,
    relationship,
    contacts: entry.contacts,
    // ДК-5: раздел покупателя («Каталог и заявки») новому партнёру не включён, его включает сотрудник
    partner_modules: { allowed: [...ALLOWED], default: [...DEFAULT_MODULES] },
    cabinet_roles: [
      ...(entry.client ? (["client"] as const) : []),
      ...(open ? (["partner"] as const) : []),
    ],
    crm_client: entry.crm,
    // КОНТР-1б: правда о кабинете — открыт ли, когда входили, что видят
    cabinet: {
      opened: roles.length > 0,
      roles: [...roles],
      sees: entry.client ? (open ? "both" : "client") : open ? "partner" : "none",
      last_login_at: lastLogin.sort().at(-1) ?? null,
      logged_in_contacts: lastLogin.length,
    },
    cabinet_modules: [
      ...(entry.client
        ? [
            "catalog_requests",
            "quotes",
            "documents",
            "contracts",
            "invoices",
            "acts",
            "deliveries",
            "company",
            "team",
            "profile",
          ]
        : []),
      ...(open
        ? relationship.modules.filter((m) => !(entry.client && m === "catalog_requests"))
        : []),
    ],
    can_manage: canManage,
    can_invite: canInvite,
  };
}

const body = async <T>(request: Request): Promise<T> => (await request.json()) as T;
const find = (id: unknown): [string, Entry] | null => {
  const key = String(id);
  const entry = state[key];
  return entry ? [key, entry] : null;
};
const missing = () => failure(404, "NOT_FOUND", "Не найдено");

function cleanModules(value: unknown): Module[] | Response {
  if (!Array.isArray(value) || value.some((m) => typeof m !== "string" || !MODULE_SET.has(m))) {
    return failure(
      422,
      "VALIDATION_FAILED",
      "Проверьте заполнение полей.",
      "module_not_allowed",
      "modules",
    );
  }
  return ALLOWED.filter((m) => value.includes(m));
}

export const erpSupplierAccessHandlers = [
  http.get("*/erp/catalog/suppliers/:id/cabinet-access", ({ params }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    const found = find(params["id"]);
    return found
      ? HttpResponse.json(view(...found, who.full, who.full || who.clientsWrite))
      : missing();
  }),
  http.post("*/erp/catalog/suppliers/:id/cabinet-access/contacts", async ({ params, request }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const found = find(params["id"]);
    if (!found) return missing();
    const data = await body<{
      name: string;
      email: string;
      phone?: string;
      language?: "ru" | "uz" | "en";
      can_act?: boolean;
    }>(request);
    const email = data.email.trim().toLowerCase();
    if (found[1].contacts.some((c) => c.email.toLowerCase() === email)) {
      return failure(409, "CONFLICT", "Контакт уже есть.", "contact_exists", "email");
    }
    const contact: SupplierCabinetContact = {
      id: String(nextContact++),
      name: data.name.trim(),
      email,
      phone: (data.phone ?? "").trim(),
      language: data.language ?? "ru",
      can_act: data.can_act ?? true,
      invited_at: null,
      last_login_at: null,
      invite_mail: null,
    };
    found[1].contacts = [...found[1].contacts, contact];
    return HttpResponse.json(contact, { status: 201 });
  }),
  http.patch(
    "*/erp/catalog/suppliers/:id/cabinet-access/contacts/:contactId",
    async ({ params, request }) => {
      const who = guard("full");
      if (isResponse(who)) return who;
      const found = find(params["id"]);
      const contact = found?.[1].contacts.find((c) => c.id === params["contactId"]);
      if (!found || !contact) return missing();
      const data = await body<Partial<SupplierCabinetContact>>(request);
      Object.assign(contact, {
        ...(data.name !== undefined ? { name: data.name.trim() } : {}),
        ...(data.email !== undefined ? { email: data.email.trim().toLowerCase() } : {}),
        ...(data.phone !== undefined ? { phone: data.phone.trim() } : {}),
        ...(data.language !== undefined ? { language: data.language } : {}),
        ...(data.can_act !== undefined ? { can_act: data.can_act } : {}),
      });
      return HttpResponse.json(contact);
    },
  ),
  http.get("*/erp/catalog/suppliers/:id/cabinet-access/responsible-options", ({ params }) => {
    const who = guard("read");
    if (isResponse(who)) return who;
    if (!find(params["id"])) return missing();
    return HttpResponse.json({ items: RESPONSIBLE_OPTIONS });
  }),
  http.patch(
    "*/erp/catalog/suppliers/:id/cabinet-access/relationship",
    async ({ params, request }) => {
      const who = guard("full");
      if (isResponse(who)) return who;
      const found = find(params["id"]);
      if (!found || !found[1].relationship) return missing();
      const data = await body<{
        modules?: unknown;
        kind?: SupplierCabinetRelationship["kind"];
        contract_number?: string;
        contract_date?: string | null;
        catalog_price_visibility?: SupplierCabinetRelationship["catalog_price_visibility"];
        responsible_id?: string | null;
      }>(request);
      if (data.responsible_id !== undefined) {
        const chosen =
          data.responsible_id === null
            ? null
            : (RESPONSIBLE_OPTIONS.find((o) => o.id === data.responsible_id) ?? undefined);
        if (chosen === undefined)
          return failure(
            422,
            "VALIDATION_FAILED",
            "Проверьте заполнение полей.",
            "validation_error",
            "responsible_id",
          );
        found[1].relationship = { ...found[1].relationship, responsible: chosen };
      }
      if (
        data.catalog_price_visibility !== undefined &&
        !["", "cabinet", "on_request"].includes(data.catalog_price_visibility)
      )
        return failure(
          422,
          "VALIDATION_FAILED",
          "Проверьте заполнение полей.",
          "validation_error",
          "catalog_price_visibility",
        );
      if (data.catalog_price_visibility !== undefined)
        found[1].relationship = {
          ...found[1].relationship,
          catalog_price_visibility: data.catalog_price_visibility,
        };
      if (data.contract_number !== undefined)
        found[1].relationship = {
          ...found[1].relationship,
          contract_number: data.contract_number,
        };
      if (data.contract_date !== undefined)
        found[1].relationship = {
          ...found[1].relationship,
          contract_date: data.contract_date,
        };
      if (data.modules !== undefined) {
        const modules = cleanModules(data.modules);
        if (modules instanceof Response) return modules;
        found[1].relationship = { ...found[1].relationship, modules };
      }
      if (data.kind !== undefined)
        found[1].relationship = { ...found[1].relationship, kind: data.kind };
      return HttpResponse.json(view(...found));
    },
  ),
  http.post("*/erp/catalog/suppliers/:id/cabinet-access/invite", async ({ params, request }) => {
    const who = guard("full", true);
    if (isResponse(who)) return who;
    const found = find(params["id"]);
    if (!found) return missing();
    const data = await body<{
      contact_id: string;
      modules?: unknown;
      kind?: SupplierCabinetRelationship["kind"];
      contract_number?: string;
      contract_date?: string | null;
      can_act?: boolean;
    }>(request);
    const contact = found[1].contacts.find((c) => c.id === data.contact_id);
    if (!contact) return missing();
    // Как в ERP: приглашающий без `supply.manage` не шлёт поля прав и не возвращает приостановленного партнёра
    if (
      !who.full &&
      (data.modules !== undefined ||
        data.kind !== undefined ||
        data.contract_number !== undefined ||
        data.contract_date !== undefined ||
        data.can_act !== undefined)
    ) {
      return failure(403, "FORBIDDEN", "Нужно право вести партнёров");
    }
    if (!who.full && found[1].relationship?.status === "suspended") {
      return failure(403, "FORBIDDEN", "Доступ приостановлен");
    }
    const modules = data.modules === undefined ? null : cleanModules(data.modules);
    if (modules instanceof Response) return modules;
    const current = found[1].relationship;
    const person = { id: "7", name: who.name };
    found[1].relationship = {
      role: "partner",
      kind: data.kind ?? current?.kind ?? "",
      modules: modules ?? current?.modules ?? [...DEFAULT_MODULES],
      catalog_price_visibility: current?.catalog_price_visibility ?? "",
      contract_number: data.contract_number ?? current?.contract_number ?? "",
      contract_date: data.contract_date ?? current?.contract_date ?? null,
      status: current?.activated_at ? "active" : "invited",
      invited_at: MOCK_NOW,
      activated_at: current?.activated_at ?? null,
      suspended_at: null,
      responsible: current?.responsible ?? person,
      invited_by: person,
    };
    contact.invited_at = MOCK_NOW;
    contact.invite_mail = { state: "queued", reason: null };
    if (data.can_act !== undefined) contact.can_act = data.can_act;
    // Приглашение партнёра с разделом покупателя просит CRM завести клиента; только продающий партнёр клиентом не становится
    // (ДК-5); клиент, уже заведённый или в конфликте, остаётся как есть.
    if (
      found[1].crm.status === "none" &&
      found[1].relationship.modules.includes("catalog_requests")
    )
      found[1].crm = { status: "requested", crm_client_id: null };
    return HttpResponse.json(view(...found, who.full, true));
  }),
  // PART-CRM: «Найден клиент CRM по ИНН. Это та же компания?» — «Да» / «Нет»
  http.post("*/erp/catalog/suppliers/:id/cabinet-access/crm-client/confirm", ({ params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const found = find(params["id"]);
    if (!found) return missing();
    if (found[1].crm.status !== "unverified") {
      return failure(409, "CONFLICT", "Проверять нечего.", "nothing_to_verify");
    }
    found[1].crm = { status: "linked", crm_client_id: found[1].crm.crm_client_id };
    found[1].client = true;
    return HttpResponse.json(view(...found));
  }),
  http.post("*/erp/catalog/suppliers/:id/cabinet-access/crm-client/reject", ({ params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const found = find(params["id"]);
    if (!found) return missing();
    if (found[1].crm.status !== "unverified") {
      return failure(409, "CONFLICT", "Проверять нечего.", "nothing_to_verify");
    }
    found[1].crm = { status: "requested", crm_client_id: null };
    return HttpResponse.json(view(...found));
  }),
  // Только для e2e: поставить блоку «Клиент в CRM» нужное состояние (удержано, непроверенное) без цепочки событий ERP и CRM.
  http.put("*/__mock/supplier-access/:id", async ({ params, request }) => {
    const found = find(params["id"]);
    if (!found) return missing();
    found[1].crm = await body<SupplierCabinetCrmClient>(request);
    return HttpResponse.json({ ok: true });
  }),
  http.post("*/erp/catalog/suppliers/:id/cabinet-access/suspend", ({ params }) => {
    const who = guard("full");
    if (isResponse(who)) return who;
    const found = find(params["id"]);
    if (!found || !found[1].relationship) return missing();
    found[1].relationship = {
      ...found[1].relationship,
      status: "suspended",
      suspended_at: MOCK_NOW,
    };
    return HttpResponse.json(view(...found));
  }),
];
