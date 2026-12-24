import { HttpResponse, http } from "msw";

import { readQuotes, writeQuotes } from "./fixtures/approvals";
import type {
  CounterpartyCard,
  CounterpartyRequisitesIn,
  CounterpartyRoleIn,
  DoNotWorkIn,
} from "../shared/api/generated/model";
import { clearMark, markOf, setMark } from "./doNotWorkMarks";
import { recordPartnerAccount } from "./edsBankChanges";
import { clearTest, isTest, setTest } from "./testMarks";
import { cabinetOf, isNotClient, markNotClient, planOf, roleStatesOf } from "./notClient";
import { failure } from "./adminUsers";
import { partnerRoleStates } from "./erpSupplierAccess";
import { readErpCatalog } from "./fixtures/erpCatalog";
import { readLeads } from "./fixtures/leads";
import { buildMe, currentActor, readSession } from "./mockSession";
import { logoUrlOf, photoUrlOf, pictureHandlers } from "./pictures";

/**
 * Карточка контрагента на моках (ADR-0028, СУЩ-2.5): компания ERP — поставщик каталога (id поставщика) или клиент CRM,
 * переданный в ERP (id = 1000 + id клиента). Роли-отметки хранятся здесь же; номера счетов полностью видит тот, у кого
 * есть раздел оплат.
 */
const CLIENT_BASE = 1000;
const marks = new Map<string, { supplier?: boolean; manufacturer?: boolean }>();
/** Реквизиты, поправленные в карточке (СУЩ-2.7): поверх данных каталога и клиентов */
const requisites = new Map<string, Partial<CounterpartyCard>>();
/** КОНТ-1: поправленные в карточке контакты клиента (e-mail, телефон, должность); читает и «Показать» из «Людей» */
export const contactEdits = new Map<
  string,
  { email?: string; phone?: string; position?: string; primary?: boolean }
>();

/** Что правка карточки контрагента меняет в значениях контакта: их показывает и карточка клиента CRM. */
export function erpValuesOf(
  id: string,
): Partial<Record<"email" | "phone" | "position", string | null>> {
  const { email, phone, position } = contactEdits.get(id) ?? {};
  const changed = Object.entries({ email, phone, position }).filter(([, v]) => v !== undefined);
  return Object.fromEntries(changed.map(([key, value]) => [key, value || null]));
}

function level(resource: "crm.clients" | "erp.stock" | "eds.payments"): string | undefined {
  const session = readSession();
  return session ? buildMe(session)?.resources[resource] : undefined;
}

function baseCardOf(id: string): CounterpartyCard | null {
  const masked = !level("eds.payments");
  const account = masked ? "…0001" : "2020 8000 9000 0000 0001";
  const mark = marks.get(id) ?? {};
  const state = readErpCatalog();
  const supplier = state.suppliers.find((row) => row.id === id);
  if (supplier) {
    const brands = state.manufacturers
      .filter((brand) => brand.company_id === id)
      .map((brand) => ({ id: brand.id, name: brand.name }));
    return {
      id,
      name: supplier.name,
      inn: supplier.tin || null,
      registration_number: supplier.registration_number || null,
      country: supplier.country || null,
      legal_address: supplier.legal_address || null,
      crm_client_id: null,
      roles: {
        client: false,
        supplier: true,
        manufacturer: mark.manufacturer ?? (supplier.is_manufacturer || brands.length > 0),
        partner: partnerRoleStates(id).length > 0,
        organization: false,
      },
      role_states: partnerRoleStates(id),
      cabinet: {
        opened: false,
        roles: [],
        sees: "none",
        last_login_at: null,
        logged_in_contacts: 0,
      },
      people: supplier.contact_person
        ? [
            {
              id: `9${id}`,
              name: supplier.contact_person,
              position: "Менеджер по продажам",
              is_primary: true,
              has_cabinet: false,
              can_act: canActOf(`9${id}`, false),
              has_phone: Boolean(supplier.phone),
              has_email: Boolean(supplier.email),
            },
          ]
        : [],
      bank_accounts: [
        {
          id: `7${id}`,
          currency: "UZS",
          bank_name: "АКБ «Демо Банк»",
          bank_country: "UZ",
          account,
          mfo: "00014",
          swift: "",
          is_default: true,
        },
      ],
      accounts_masked: masked,
      brands,
    };
  }
  const client = readLeads().clients.find((row) => String(CLIENT_BASE + row.id) === id);
  if (!client?.in_erp) return null;
  return {
    id,
    name: client.name,
    inn: client.inn ?? null,
    registration_number: null,
    country: "Узбекистан",
    legal_address: null,
    crm_client_id: client.id,
    roles: {
      client: !isNotClient(id),
      supplier: mark.supplier ?? false,
      manufacturer: mark.manufacturer ?? false,
      partner: false,
      organization: false,
    },
    role_states: roleStatesOf(id),
    cabinet: cabinetOf(id),
    people: client.contacts.map((contact, index) => ({
      id: String(contact.id),
      name: contact.name,
      position: contact.position ?? null,
      is_primary: index === 0,
      has_cabinet: false,
      can_act: canActOf(String(contact.id), index === 0),
      has_phone: Boolean(contact.phone),
      has_email: Boolean(contact.email),
    })),
    bank_accounts: [],
    accounts_masked: masked,
    brands: [],
    // ДС-1: у клиентов с чётным номером договор продлится сам, у остальных срок вышел и новые КП не создаются
    contract_term:
      client.id % 2 === 0
        ? {
            contract_id: 900 + client.id,
            number: `ДОГ-2026/${String(client.id).padStart(3, "0")}`,
            state: "renews",
            valid_until: "2026-12-31",
            last_notice_date: "2026-12-01",
            foreign: false,
            blocks_new_work: false,
          }
        : {
            contract_id: 900 + client.id,
            number: `ДОГ-2025/${String(client.id).padStart(3, "0")}`,
            state: "expired",
            valid_until: "2025-12-31",
            last_notice_date: "2025-12-01",
            foreign: false,
            blocks_new_work: true,
          },
  };
}

const notFound = () => failure(404, "NOT_FOUND", "Контрагент не найден.", "erp");

function guard(write = false) {
  if (!readSession()) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
  const allowed = write
    ? level("erp.stock") === "full"
    : level("crm.clients") || level("erp.stock");
  return allowed
    ? null
    : failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
}

/** КЛИЕНТ-1: «Может подтверждать» контактов в памяти мока; первый контакт нового клиента — с правом (как заводит передача). */
const rights = new Map<string, boolean>();
function canActOf(personId: string, fallback: boolean): boolean {
  return rights.get(personId) ?? fallback;
}

/** Своя форма карточки для сценариев e2e (длинное название, свои контакты): `localStorage["rt-pf-mock-card-shape"]` */
function shapeOf(id: string): { name?: string; people?: CounterpartyCard["people"] } | null {
  try {
    const raw = globalThis.localStorage.getItem("rt-pf-mock-card-shape");
    const found = raw
      ? (JSON.parse(raw) as { id?: string; name?: string; people?: CounterpartyCard["people"] })
      : null;
    return found?.id === id ? found : null;
  } catch {
    return null;
  }
}

function cardOf(id: string): CounterpartyCard | null {
  const base = baseCardOf(id);
  if (!base) return null;
  const shape = shapeOf(id);
  const card = {
    ...base,
    ...(shape?.name ? { name: shape.name } : {}),
    people: shape?.people ?? base.people,
  };
  return {
    ...card,
    ...requisites.get(id),
    do_not_work: markOf(id),
    is_test: isTest(id),
    // ЕД-5, СУЩ-3: логотип и фото контактов — те же адреса, что отдаёт BFF (версия в `?v=`)
    logo_url: logoUrlOf(id),
    people: card.people.map((person) => {
      const edit = contactEdits.get(person.id);
      return {
        ...person,
        position: (edit?.position ?? person.position) || null,
        has_phone: Boolean(edit?.phone ?? person.has_phone),
        has_email: Boolean(edit?.email ?? person.has_email),
        // «Главный» один: отметка в карточке снимает прежнего
        is_primary: card.people.some((p) => contactEdits.get(p.id)?.primary)
          ? Boolean(edit?.primary)
          : person.is_primary,
        photo_url: photoUrlOf(person.id),
      };
    }),
  };
}

export const counterpartyHandlers = [
  ...pictureHandlers(cardOf),
  http.patch("*/people/contacts/:id/cabinet-right", async ({ params, request }) => {
    const denied = guard();
    if (denied) return denied;
    if (level("crm.clients") !== "full" && level("erp.stock") !== "full") {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
    }
    const body = (await request.json()) as { can_act: boolean };
    const id = String(params["id"]);
    rights.set(id, body.can_act);
    return HttpResponse.json({ id, can_act: body.can_act });
  }),
  http.patch("*/people/contacts/:id", async ({ params, request }) => {
    const denied = guard();
    if (denied) return denied;
    if (level("crm.clients") !== "full" && level("erp.stock") !== "full") {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
    }
    const id = String(params["id"]);
    const body = (await request.json()) as {
      email?: string;
      phone?: string;
      position?: string;
      is_primary?: boolean;
    };
    const email = body.email?.trim().toLowerCase();
    if (email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "erp", {
        reason: "invalid_email",
        fields: ["email"],
      });
    }
    // Переданный клиент, ERP не отвечает: правка отклоняется целиком (PTY-16)
    if (email === "erp-down@rel.example") {
      return failure(503, "BACKEND_UNAVAILABLE", "Сервис временно недоступен.", "erp", {
        reason: "erp_unavailable",
      });
    }
    const used = readLeads().clients.some((row) =>
      row.contacts.some(
        (c) => String(c.id) !== id && (contactEdits.get(String(c.id))?.email ?? c.email) === email,
      ),
    );
    if (email && used) {
      return failure(409, "CONFLICT", "Этот адрес уже у другого контакта.", "erp", {
        reason: "contact_exists",
        fields: ["email"],
      });
    }
    const { is_primary: primary, ...fields } = body;
    const next = {
      ...contactEdits.get(id),
      ...fields,
      ...(email === undefined ? {} : { email }),
      ...(primary ? { primary: true } : {}),
    };
    contactEdits.set(id, next);
    // КП без получателя (rt.mock.no-recipient): после отметки «главного» получатель у таких КП появляется
    if (primary) {
      writeQuotes(
        readQuotes().map((q) =>
          q.channels?.contact_name == null && q.channels
            ? {
                ...q,
                channels: { ...q.channels, contact_name: "Алия Демо", contact_id: Number(id) },
              }
            : q,
        ),
      );
    }
    return HttpResponse.json({
      id,
      position: next.position || null,
      is_primary: Boolean(next.primary),
      has_email: Boolean(next.email),
      has_phone: Boolean(next.phone),
    });
  }),
  http.patch("*/people/counterparties/:id", async ({ params, request }) => {
    const denied = guard();
    if (denied) return denied;
    if (level("crm.clients") !== "full" && level("erp.stock") !== "full") {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
    }
    const id = String(params["id"]);
    if (!cardOf(id)) return notFound();
    const body = (await request.json()) as CounterpartyRequisitesIn;
    const taken =
      body.inn && readErpCatalog().suppliers.some((row) => row.id !== id && row.tin === body.inn);
    if (taken) {
      return failure(409, "CONFLICT", "Такая компания уже есть.", "erp", {
        reason: "company_exists",
      });
    }
    const patch: Partial<CounterpartyCard> = {};
    if (body.name !== undefined) patch.name = body.name.trim();
    if (body.inn !== undefined) patch.inn = body.inn;
    if (body.registration_number !== undefined)
      patch.registration_number = body.registration_number;
    if (body.legal_address !== undefined) patch.legal_address = body.legal_address;
    requisites.set(id, { ...requisites.get(id), ...patch });
    return HttpResponse.json(cardOf(id));
  }),
  // Х-8: «Не работать» ставит и снимает тот, кто правит реквизиты (раздел клиентов или каталога — полный)
  http.post("*/people/counterparties/:id/do-not-work", async ({ params, request }) => {
    const denied = guard();
    if (denied) return denied;
    if (level("crm.clients") !== "full" && level("erp.stock") !== "full") {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
    }
    const id = String(params["id"]);
    const card = cardOf(id);
    if (!card) return notFound();
    const body = (await request.json()) as DoNotWorkIn;
    setMark(id, card.name, {
      reason: body.reason.trim(),
      set_by: currentActor()?.name ?? null,
      set_at: new Date().toISOString(),
      until: body.until ?? null,
    });
    return HttpResponse.json(cardOf(id));
  }),
  http.delete("*/people/counterparties/:id/do-not-work", ({ params }) => {
    const denied = guard();
    if (denied) return denied;
    if (level("crm.clients") !== "full" && level("erp.stock") !== "full") {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
    }
    const id = String(params["id"]);
    if (!cardOf(id)) return notFound();
    clearMark(id);
    return HttpResponse.json(cardOf(id));
  }),
  // ПАРТНЁР-ЗАМЕЧАНИЯ: новый счёт партнёра со слов — встаёт в очередь «Смена реквизитов»
  http.post("*/people/counterparties/:id/bank-account-on-behalf", async ({ params, request }) => {
    const body = (await request.json()) as Parameters<typeof recordPartnerAccount>[1];
    // КЛИЕНТ-ЗАМЕЧАНИЯ: счёт клиента вносит менеджер (`crm.clients` — полный), партнёра — снабжение (`erp.stock`)
    const denied =
      body.party === "client"
        ? !readSession()
          ? failure(401, "SESSION_EXPIRED", "Сессия истекла")
          : level("crm.clients") === "full"
            ? null
            : failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff")
        : guard(true);
    if (denied) return denied;
    const id = String(params["id"]);
    if (!cardOf(id)) return notFound();
    const made = recordPartnerAccount(id, body);
    if (made === "pending") {
      return HttpResponse.json(
        {
          code: "CONFLICT",
          message: "По этой компании уже есть запрос на проверке.",
          details: { reason: "bank_change_already_pending" },
        },
        { status: 409 },
      );
    }
    return HttpResponse.json(made, { status: 201 });
  }),
  // ТЕСТ-1: «Тестовая» ставит и снимает тот, кто правит реквизиты; повтор безопасен
  http.post("*/people/counterparties/:id/test", ({ params }) => {
    const denied = guard();
    if (denied) return denied;
    if (level("crm.clients") !== "full" && level("erp.stock") !== "full") {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
    }
    const id = String(params["id"]);
    if (!cardOf(id)) return notFound();
    setTest(id);
    return HttpResponse.json(cardOf(id));
  }),
  http.delete("*/people/counterparties/:id/test", ({ params }) => {
    const denied = guard();
    if (denied) return denied;
    if (level("crm.clients") !== "full" && level("erp.stock") !== "full") {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
    }
    const id = String(params["id"]);
    if (!cardOf(id)) return notFound();
    clearTest(id);
    return HttpResponse.json(cardOf(id));
  }),
  // КОНТР-1б: «Не клиент» — что изменится и само действие (право — как у реквизитов)
  http.get("*/people/counterparties/:id/not-client", ({ params }) => {
    const denied = guard();
    if (denied) return denied;
    const id = String(params["id"]);
    return cardOf(id) ? HttpResponse.json(planOf(id, true)) : notFound();
  }),
  http.post("*/people/counterparties/:id/not-client", ({ params }) => {
    const denied = guard();
    if (denied) return denied;
    if (level("crm.clients") !== "full" && level("erp.stock") !== "full") {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
    }
    const id = String(params["id"]);
    if (!cardOf(id)) return notFound();
    const result = planOf(id, false);
    markNotClient(id);
    return HttpResponse.json({ result, card: cardOf(id) });
  }),
  http.get("*/people/clients/:id/counterparty", ({ params }) => {
    const denied = guard();
    if (denied) return denied;
    const card = cardOf(String(CLIENT_BASE + Number(params["id"])));
    return card ? HttpResponse.json(card) : notFound();
  }),
  http.get("*/people/counterparties/:id", ({ params }) => {
    const denied = guard();
    if (denied) return denied;
    const card = cardOf(String(params["id"]));
    return card ? HttpResponse.json(card) : notFound();
  }),
  http.post("*/people/counterparties/:id/roles", async ({ params, request }) => {
    const denied = guard(true);
    if (denied) return denied;
    const id = String(params["id"]);
    const before = cardOf(id);
    // не карточка каталога — компания поля выбора (`counterpartyPick.ts`), её роль ставит следующий обработчик
    if (!before) return;
    const body = (await request.json()) as CounterpartyRoleIn;
    const state = readErpCatalog();
    const inUse =
      !body.on &&
      (body.role === "supplier"
        ? state.suppliers.some((row) => row.id === id)
        : state.manufacturers.some((brand) => brand.company_id === id));
    if (inUse) {
      return failure(409, "CONFLICT", "Роль занята.", "erp", { reason: "role_in_use" });
    }
    marks.set(id, { ...marks.get(id), [body.role]: body.on });
    return HttpResponse.json(cardOf(id));
  }),
];
