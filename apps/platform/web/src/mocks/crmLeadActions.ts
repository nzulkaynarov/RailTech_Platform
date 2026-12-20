import { HttpResponse, http } from "msw";

import type {
  AssignLeadIn,
  CloseReasonOption,
  LeadAccess,
  PersonRef,
  CloseLeadIn,
  DiscardLeadIn,
  HandLeadToPartnerIn,
  HandedLeadRows,
  LeadContactsIn,
  LeadContactsSaved,
  LeadDuplicate,
  SnoozeLeadIn,
} from "../shared/api/generated/model";
import { failure } from "./adminUsers";
import { isPartnerRow, pickedCompanyById } from "./counterpartyPick";
import { leadManagers } from "./crmMessages";
import { teamOf } from "./leadTeam";
import { readLeads, writeLeads, type LeadMockRow } from "./fixtures/leads";
import { readMessages, writeMessages, type LeadMock } from "./fixtures/messages";
import { buildMe, currentActor, readSession } from "./mockSession";
import { initialsOf } from "./profileStore";

/**
 * Моки ручек лида (LH-1): закрыть, передать коллеге, отбросить, открыть заново, «Принято к сведению», отложить, правка
 * контактов. Два хранилища — «Ждут ответа» и «Лиды» — меняются вместе, как у CRM один лид. Права — `crm.leads` полный;
 * отказы — коды CRM в `details.reason` (`take_first`, `not_closed`, `invalid_phone`), чтобы экран и e2e видели настоящее.
 */
/** Только для тестов: тела правок контактов, как их увидел BFF (какие поля ушли) */
export const patchBodies: LeadContactsIn[] = [];

/** Справочник причин ERP, значения «для лида» (как отдаёт CRM в `reasons`): код и подписи на трёх языках. */
export const MOCK_CLOSE_REASONS: CloseReasonOption[] = [
  { code: "PRICE", name: { ru: "Дорого", uz: "Qimmat", en: "Too expensive" } },
  {
    code: "COMPETITOR",
    name: { ru: "Выбрали конкурента", uz: "Raqobatçini tanladi", en: "Chose a competitor" },
  },
  { code: "NO_BUDGET", name: { ru: "Нет бюджета", uz: "Byudjet yöq", en: "No budget" } },
  { code: "NOT_RELEVANT", name: { ru: "Не актуально", uz: "Dolzarb emas", en: "Not relevant" } },
  {
    code: "NO_CONTACT",
    name: { ru: "Не вышли на связь", uz: "Aloqaga çiqmadi", en: "Could not be reached" },
  },
  { code: "OTHER", name: { ru: "Другое", uz: "Boşqa", en: "Other" }, requires_comment: true },
];

function guard() {
  const session = readSession();
  if (!session) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
  if (buildMe(session)?.resources["crm.leads"] === "full") return null;
  return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff", {
    resource: "crm.leads",
    need: "full",
  });
}

/** Когда лид передан партнёру (в памяти страницы; после перезагрузки — момент запроса истории) */
const handedAt = new Map<string, string>();

const notFound = () => failure(404, "NOT_FOUND", "Лид не найден.", "crm");
const ok = () => HttpResponse.json({ id: null, ok: true });

function me() {
  const actor = currentActor();
  const name = actor?.name ?? "Сотрудник";
  return { id: actor?.id ?? "0", name, initials: initialsOf(name) };
}

/**
 * Что CRM разрешает сотруднику с лидом (LEAD-CLOSE-PATH): лид без ведущего или свой — всё; чужой — только администратору
 * (в жизни ещё держателю зоны «Первый контакт»/«Продажи»), и тогда в ответе названо, кто ведёт.
 */
/** Текст «менеджер подключился» из настроек бота по умолчанию (ru). */
export function joinedNotice(manager: string): string {
  return `Здравствуйте! Вашим вопросом занимается ${manager}, ответ придёт в этот чат.`;
}

export function leadAccessFor(assigned: PersonRef | null, ownerMode = "manager"): LeadAccess {
  const session = readSession();
  const admin = (session && buildMe(session)?.resources["admin"]) === "full";
  const override = (session && buildMe(session)?.resources["crm.leads.override"]) === "full";
  const mine = assigned === null || assigned.id === currentActor()?.id;
  const bot = ownerMode !== "manager";
  const strong = admin || override;
  const allowed = mine || strong;
  const claim = assigned === null || (mine && bot) || (!mine && bot && !override);
  return {
    close: allowed,
    discard: allowed,
    take: claim || (override && !mine),
    // ЛИД-4: «Передать коллеге» — лид человека из зоны, которую держит сотрудник
    reassign: mine || (teamOf(currentActor()?.id)?.has(assigned.id) ?? false),
    reply: (mine && !bot) || claim || override,
    create_request: mine || override,
    edit: mine || override,
    snooze: mine || override,
    hand_over: assigned === null || bot,
    return_to_bot: (mine && !bot) || override,
    take_asks_phone: bot && (claim || (override && !mine)),
    who_can: assigned !== null && !mine ? [assigned] : [],
    // OUT-A1: чат-лид у бота — клиент получит «менеджер подключился» (то же, что считает CRM)
    ...(bot && (claim || (override && !mine))
      ? { take_notice: joinedNotice(currentActor()?.name ?? "") }
      : {}),
    led_by: !mine && strong ? assigned : null,
  };
}

interface Found {
  number: string;
  leads: ReturnType<typeof readLeads>;
  messages: ReturnType<typeof readMessages>;
  row: LeadMockRow | undefined;
  dialog: LeadMock | undefined;
}

function find(lead: string): Found | null {
  const number = lead.toUpperCase();
  const leads = readLeads();
  const messages = readMessages();
  const row = leads.leads.find((l) => l.row.lead === number);
  const dialog = messages.leads.find((l) => l.item.lead === number);
  return row || dialog ? { number, leads, messages, row, dialog } : null;
}

/** Закрывающий становится ведущим: так делает CRM, когда лид без владельца или закрывает не владелец. */
function takeFor(found: Found, taker: PersonRef): void {
  for (const card of [found.dialog?.card, found.row?.card]) if (card) card.assigned = taker;
  if (found.dialog) found.dialog.item.assigned = taker;
  if (found.row) found.row.row.assigned = taker;
}

function save(found: Found): void {
  writeLeads(found.leads);
  writeMessages(found.messages);
}

function setStatus(found: Found, status: LeadMockRow["row"]["status"]): void {
  if (!found.row) return;
  found.row.row.status = status;
  found.row.card.status = status;
}

/** Лид вышел из очереди «Ждут ответа»: бот снова ведёт диалог, передача закрыта. */
function leaveQueue(found: Found): void {
  if (!found.dialog) return;
  found.dialog.hidden = true;
  found.dialog.card.owner_mode = "bot";
  found.dialog.card.handoff = null;
  found.dialog.item.handoff = null;
  if (found.row) {
    found.row.card.handoff = null;
    found.row.row.handoff_open = false;
    found.row.row.overdue = false;
  }
}

/** Телефон как у CRM: международный вид; местный номер без кода — +998 */
function normalizePhone(raw: string): string | null {
  const digits = raw.replace(/[^\d]/g, "");
  if (raw.trim().startsWith("+") && digits.length >= 8) return `+${digits}`;
  if (digits.length === 9) return `+998${digits}`;
  if (digits.startsWith("998") && digits.length === 12) return `+${digits}`;
  return null;
}

export const crmLeadActionsHandlers = [
  http.get("*/api/v1/crm/lead-close-options", () => {
    const denied = guard();
    if (denied) return denied;
    return HttpResponse.json({
      reasons: MOCK_CLOSE_REASONS,
      lost_reasons: MOCK_CLOSE_REASONS.map((r) => r.name.ru),
      won_by_erp: false,
    });
  }),

  http.get("*/api/v1/crm/lead-colleagues", ({ request }) => {
    const denied = guard();
    if (denied) return denied;
    const self = currentActor()?.id;
    // Как CRM: держателю зоны, передающему лид своей команды, — люди его зон и он сам (ЛИД-4)
    const lead = new URL(request.url).searchParams.get("lead");
    const found = lead ? find(lead) : null;
    const owner = found?.dialog?.card.assigned ?? found?.row?.card.assigned ?? null;
    const team = teamOf(self);
    if (owner && team?.has(owner.id)) {
      return HttpResponse.json({
        items: leadManagers().filter((m) => team.has(m.id) || m.id === self),
      });
    }
    return HttpResponse.json({ items: leadManagers().filter((m) => m.id !== self) });
  }),

  http.post("*/api/v1/crm/messages/:lead/close", async ({ params, request }) => {
    const denied = guard();
    if (denied) return denied;
    const found = find(String(params["lead"]));
    if (!found) return notFound();
    const body = (await request.json()) as CloseLeadIn;
    const assigned = found.dialog?.card.assigned ?? found.row?.card.assigned ?? null;
    if (!leadAccessFor(assigned).close) {
      return failure(403, "FORBIDDEN", "Лида ведёт другой сотрудник.", "crm", {
        reason: "not_lead_owner",
      });
    }
    takeFor(found, me());
    setStatus(found, body.outcome === "won" ? "client" : "lost");
    if (found.row) {
      // как CRM: код из справочника — запись хранит код, текст — русская подпись; неизвестный — «Другое»
      const picked =
        body.outcome === "lost"
          ? (MOCK_CLOSE_REASONS.find((r) => r.code === body.lost_reason) ??
            MOCK_CLOSE_REASONS[MOCK_CLOSE_REASONS.length - 1])
          : null;
      for (const target of [found.row.row, found.row.card]) {
        target.lost_reason = picked?.name.ru ?? null;
        target.lost_reason_code = picked?.code ?? null;
        target.lost_reason_names = picked?.name ?? null;
      }
    }
    leaveQueue(found);
    save(found);
    return ok();
  }),

  http.post("*/api/v1/crm/messages/:lead/assign", async ({ params, request }) => {
    const denied = guard();
    if (denied) return denied;
    const found = find(String(params["lead"]));
    if (!found) return notFound();
    const body = (await request.json()) as AssignLeadIn;
    const target = leadManagers().find((m) => m.id === body.user_id);
    if (!target) {
      return failure(422, "VALIDATION_FAILED", "Выберите активного менеджера.", "crm", {
        reason: "inactive_colleague",
        fields: ["user_id"],
      });
    }
    // Держатель зоны передаёт людям своих зон или себе (ЛИД-4)
    const owner = found.dialog?.card.assigned ?? found.row?.card.assigned ?? null;
    const team = teamOf(currentActor()?.id);
    if (owner && team?.has(owner.id) && !team.has(target.id) && target.id !== currentActor()?.id) {
      return failure(422, "VALIDATION_FAILED", "Выберите коллегу из своих зон.", "crm", {
        reason: "inactive_colleague",
        fields: ["user_id"],
      });
    }
    for (const card of [found.dialog?.card, found.row?.card]) if (card) card.assigned = target;
    if (found.dialog) found.dialog.item.assigned = target;
    if (found.row) found.row.row.assigned = target;
    save(found);
    return ok();
  }),

  http.post("*/api/v1/crm/messages/:lead/discard", async ({ params, request }) => {
    const denied = guard();
    if (denied) return denied;
    const found = find(String(params["lead"]));
    if (!found) return notFound();
    const body = (await request.json()) as DiscardLeadIn;
    const assigned = found.dialog?.card.assigned ?? found.row?.card.assigned ?? null;
    if (!leadAccessFor(assigned).discard) {
      return failure(403, "FORBIDDEN", "Лида ведёт другой сотрудник.", "crm", {
        reason: "not_lead_owner",
      });
    }
    if (body.kind === "duplicate") {
      const target = body.duplicate_of ? find(body.duplicate_of) : null;
      if (!target || target.number === found.number || target.row?.card.discarded) {
        return failure(422, "VALIDATION_FAILED", "Выберите другой лид.", "crm", {
          fields: ["duplicate_of"],
        });
      }
    }
    if (body.kind === "test") {
      // «Тест» обезличен и для экрана больше не существует, как после /delete в боте
      found.leads.leads = found.leads.leads.filter((l) => l.row.lead !== found.number);
      found.messages.leads = found.messages.leads.filter((l) => l.item.lead !== found.number);
      save(found);
      return ok();
    }
    setStatus(found, "lost");
    if (found.row) {
      found.row.card.discarded = body.kind;
      found.row.row.discarded = body.kind;
      found.row.card.duplicate_of = body.duplicate_of ?? null;
    }
    leaveQueue(found);
    save(found);
    return ok();
  }),

  // LEAD-CLOSE-2: «Передан партнёру» — партнёр обязателен и должен быть компанией с ролью партнёра (как проверяет BFF)
  http.post("*/api/v1/crm/messages/:lead/hand-to-partner", async ({ params, request }) => {
    const denied = guard();
    if (denied) return denied;
    const found = find(String(params["lead"]));
    if (!found) return notFound();
    const body = (await request.json()) as HandLeadToPartnerIn;
    const assigned = found.dialog?.card.assigned ?? found.row?.card.assigned ?? null;
    if (!leadAccessFor(assigned).close) {
      return failure(403, "FORBIDDEN", "Лида ведёт другой сотрудник.", "crm", {
        reason: "not_lead_owner",
      });
    }
    const company = pickedCompanyById(body.partner);
    if (!company || !isPartnerRow(company)) {
      return failure(422, "VALIDATION_FAILED", "Выберите партнёра из списка.", "bff", {
        fields: ["partner"],
        reason: "partner_invalid",
      });
    }
    const prior = found.row?.row.status;
    if (prior === "lost" || prior === "client" || prior === "handed_partner") {
      return failure(409, "CONFLICT", "Лид уже закрыт.", "crm", { reason: "request_not_allowed" });
    }
    takeFor(found, me());
    setStatus(found, "handed_partner");
    if (found.row) {
      found.row.card.handed_to_partner = {
        company: company.id,
        name: company.name,
        comment: body.comment ?? null,
      };
      handedAt.set(found.number, new Date().toISOString());
    }
    leaveQueue(found);
    save(found);
    return ok();
  }),

  // История компании-партнёра: лиды, которые ей передали
  http.get("*/api/v1/people/counterparties/:id/handed-leads", ({ params }) => {
    if (!readSession()) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    const company = String(params["id"]);
    const items = readLeads()
      .leads.filter((l) => l.card.handed_to_partner?.company === company)
      .map((l) => ({
        lead: l.row.lead,
        name: l.row.name,
        handed_at: handedAt.get(l.row.lead) ?? new Date().toISOString(),
        comment: l.card.handed_to_partner?.comment ?? null,
      }));
    return HttpResponse.json({ items } satisfies HandedLeadRows);
  }),

  http.post("*/api/v1/crm/messages/:lead/reopen", ({ params }) => {
    const denied = guard();
    if (denied) return denied;
    const found = find(String(params["lead"]));
    if (!found) return notFound();
    const status = found.row?.row.status;
    if (status !== "lost" && status !== "client" && status !== "handed_partner") {
      return failure(409, "CONFLICT", "Лид не закрыт.", "bff", { reason: "not_closed" });
    }
    const taker = me();
    setStatus(found, "dialog");
    if (found.row) {
      found.row.card.assigned = taker;
      found.row.row.assigned = taker;
      found.row.card.discarded = null;
      found.row.row.discarded = null;
      for (const target of [found.row.row, found.row.card]) {
        target.lost_reason = null;
        target.lost_reason_code = null;
        target.lost_reason_names = null;
      }
      found.row.card.duplicate_of = null;
      found.row.card.handed_to_partner = null;
    }
    if (found.dialog) {
      found.dialog.hidden = false;
      found.dialog.card.assigned = taker;
      found.dialog.item.assigned = taker;
      found.dialog.card.owner_mode = "manager";
    }
    save(found);
    return ok();
  }),

  http.post("*/api/v1/crm/messages/:lead/acknowledge", ({ params }) => {
    const denied = guard();
    if (denied) return denied;
    const found = find(String(params["lead"]));
    if (!found) return notFound();
    const handoff = found.dialog?.item.handoff;
    if (!handoff || handoff.priority !== "info" || handoff.state === "taken") {
      return failure(409, "CONFLICT", "Нет открытой передачи.", "crm", {
        reason: "no_open_handoff",
      });
    }
    leaveQueue(found);
    save(found);
    return ok();
  }),

  http.post("*/api/v1/crm/messages/:lead/snooze", async ({ params, request }) => {
    const denied = guard();
    if (denied) return denied;
    const found = find(String(params["lead"]));
    if (!found?.dialog) return notFound();
    const body = (await request.json()) as SnoozeLeadIn;
    const handoff = found.dialog.item.handoff;
    if (!handoff || handoff.state === "taken") {
      return failure(409, "CONFLICT", "Нет открытой передачи.", "crm", {
        reason: "no_open_handoff",
      });
    }
    const hours = { hour: 1, day: 24, three_days: 72 }[body.period];
    const until = new Date(Date.now() + hours * 3_600_000).toISOString();
    found.dialog.item.handoff = { ...handoff, state: "snoozed", snoozed_until: until };
    found.dialog.card.handoff = found.dialog.item.handoff;
    save(found);
    return ok();
  }),

  http.post("*/api/v1/crm/messages/:lead/unsnooze", ({ params }) => {
    const denied = guard();
    if (denied) return denied;
    const found = find(String(params["lead"]));
    if (!found?.dialog) return notFound();
    const handoff = found.dialog.item.handoff;
    if (handoff?.state !== "snoozed") {
      return failure(409, "CONFLICT", "Нет отложенной передачи.", "crm", {
        reason: "no_open_handoff",
      });
    }
    found.dialog.item.handoff = { ...handoff, state: "open", snoozed_until: null };
    found.dialog.card.handoff = found.dialog.item.handoff;
    save(found);
    return ok();
  }),

  http.patch("*/api/v1/crm/leads/:lead", async ({ params, request }) => {
    const denied = guard();
    if (denied) return denied;
    const found = find(String(params["lead"]));
    if (!found?.row) return notFound();
    const body = (await request.json()) as LeadContactsIn;
    patchBodies.push(body);
    const bad = (reason: string, field: string) =>
      failure(422, "VALIDATION_FAILED", "Проверьте поле.", "crm", { reason, fields: [field] });
    const { card, row } = found.row;
    let phone = card.contacts.phone;
    let email = card.contacts.email;
    if (body.name !== undefined) {
      if (!body.name.trim()) return bad("name_required", "name");
      card.name = body.name.trim();
      row.name = body.name.trim();
    }
    if (body.phone !== undefined) {
      const raw = (body.phone ?? "").trim();
      phone = raw ? normalizePhone(raw) : null;
      if (raw && !phone) return bad("invalid_phone", "phone");
    }
    if (body.email !== undefined) {
      const raw = (body.email ?? "").trim().toLowerCase();
      if (raw && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(raw)) return bad("invalid_email", "email");
      email = raw || null;
    }
    card.contacts.phone = phone;
    card.contacts.email = email;
    if (body.company !== undefined) card.contacts.company = body.company?.trim() || null;
    const duplicates: LeadDuplicate[] = found.leads.leads
      .filter((l) => l.row.lead !== found.number)
      .flatMap((l) => [
        ...(phone && l.card.contacts.phone === phone
          ? [{ kind: "lead", lead: l.row.lead, client_id: null, name: l.card.name, field: "phone" }]
          : []),
        ...(email && l.card.contacts.email === email
          ? [{ kind: "lead", lead: l.row.lead, client_id: null, name: l.card.name, field: "email" }]
          : []),
      ])
      .map((d) => d as LeadDuplicate);
    if (found.dialog) {
      found.dialog.card.name = card.name;
      found.dialog.item.name = card.name;
      found.dialog.card.contacts = { ...found.dialog.card.contacts, ...card.contacts };
    }
    save(found);
    const out: LeadContactsSaved = { duplicates };
    return HttpResponse.json(out);
  }),
];
