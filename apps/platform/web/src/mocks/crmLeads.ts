import { HttpResponse, http } from "msw";

import type {
  CallNoteView,
  ClientCard,
  ClientContactIn,
  ClientInvitation,
  ClientRequestRow,
  EdsFile,
  InvitationResendIn,
  InviteTargetIn,
  InviteTargetView,
  LeadCard,
  LeadCreated,
  LeadFileAttached,
  LeadIn,
  LeadPage,
  LeadViewCounts,
  PartnerHandoffIn,
  LeadRow,
  PartnerHandoffView,
  PeopleLead,
  PeopleLeadContacts,
  RequestCallNoteIn,
  RequestCreatedView,
  RequestFileFromMessageIn,
  RequestFormIn,
  RequestRetriedView,
} from "../shared/api/generated/model";
import { failure } from "./adminUsers";
import { joinedNotice, leadAccessFor } from "./crmLeadActions";
import { teamOf } from "./leadTeam";
import { parseUploadedFile } from "./edsDocuments";
import { readCompanyMock } from "./fixtures/company";
import { mockFlag, readMessages, writeMessages } from "./fixtures/messages";
import {
  type LeadMockRow,
  type LeadsMock,
  MOCK_ERP_DOWN_KEY,
  clientRow,
  lead as buildLead,
  inLeadView,
  openLeadRows,
  readLeads,
  writeLeads,
} from "./fixtures/leads";
import { buildMe, currentActor, readSession } from "./mockSession";
import { initialsOf } from "./profileStore";
import { logoUrlOf } from "./pictures";
import { roleStatesOf } from "./notClient";
import { erpValuesOf } from "./counterparties";
import { markOf } from "./doNotWorkMarks";
import { inScope, isTest } from "./testMarks";

/**
 * Моки «Клиенты · Лиды, Клиенты и „Создать заявку“» (D1-2b). Права — как в BFF: лиды — `crm.leads`, клиенты и
 * заявки — `crm.clients`; чтение — от уровня «чтение», изменения — «полный». Отказы формы — коды CRM в `details.reason`
 * (`handoff_no_consent`, `consent_via_bot`, `contact_channel_required`, `request_not_allowed`, `request_not_failed`), чтобы
 * экран и e2e видели настоящее поведение. Повтор формы с тем же `request_key` — 200 с той же заявкой, без второй строки.
 */
type Level = "read" | "full";
type Resource = "crm.leads" | "crm.clients";

const MAX_UPLOAD = 25 * 1024 * 1024;
/** Флаг мока: CRM не принимает файл к лиду (503) — форма «Создать · Лид» оставляет лид и просит повторить */
export const MOCK_LEAD_FILE_DOWN_KEY = "rt-pf-mock-lead-file-down";
const ALLOWED_TYPES =
  /^(application\/pdf|image\/|application\/(msword|vnd\.ms-|vnd\.openxmlformats-officedocument\.))/;
const ALLOWED_EXTENSIONS = /\.(pdf|png|jpe?g|gif|webp|tiff?|docx?|xlsx?|pptx?)$/i;

function guard(resource: Resource, need: Level) {
  const session = readSession();
  if (!session) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
  const level = buildMe(session)?.resources[resource];
  if (level === "full" || (need === "read" && level === "read")) return null;
  return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff", {
    resource,
    need,
  });
}

/** Клиенты CRM со ссылками на компанию ERP: строки списка клиентов и таблицы «Контрагенты» (КОНТР-1). */
export function mockClientRows(test: string | null, search: string | null) {
  const q = (search ?? "").trim().toLowerCase();
  // ТЕСТ-1: без `test` тестовых компаний в списке нет; `only` — вкладка «Тестовые»
  return readLeads()
    .clients.filter((c) => inScope(c.in_erp ? String(1000 + c.id) : null, test))
    .filter((c) => !q || c.name.toLowerCase().includes(q) || (c.inn ?? "").includes(q))
    .map((c) => ({
      ...clientRow(c),
      do_not_work: markOf(String(1000 + c.id)) !== null,
      is_test: isTest(String(1000 + c.id)),
      logo_url: c.in_erp ? logoUrlOf(String(1000 + c.id)) : null,
      company_id: c.in_erp ? String(1000 + c.id) : null,
      roles: c.in_erp ? roleStatesOf(String(1000 + c.id)) : null,
    }));
}

function findLead(state: LeadsMock, lead: string | null | undefined): LeadMockRow | undefined {
  if (!lead) return undefined;
  return state.leads.find((l) => l.row.lead === lead.toUpperCase());
}

const leadNotFound = () => failure(404, "NOT_FOUND", "Лид не найден.", "crm");
const clientNotFound = () => failure(404, "NOT_FOUND", "Клиент не найден.", "crm");

function rejected(
  status: 409 | 422,
  reason: string,
  message: string,
  fields?: string[],
  extra: Record<string, unknown> = {},
) {
  return failure(status, status === 409 ? "CONFLICT" : "VALIDATION_FAILED", message, "crm", {
    reason,
    ...(fields ? { fields } : {}),
    ...extra,
  });
}

function nextNumber(state: LeadsMock): string {
  const number = `RQ-2026-${String(state.nextNumber).padStart(3, "0")}`;
  state.nextNumber += 1;
  return number;
}

/** Отказы «Создать заявку» — в том же порядке, что в CRM. */
function validateRequest(body: RequestFormIn, lead: LeadMockRow | undefined): Response | null {
  // ВХОД-1: компания без лида и без карточки клиента (письмо) — клиента заводит сама заявка
  if (!lead && !body.client_id && !body.company) {
    return rejected(422, "client_required", "Укажите клиента или компанию.", ["client_id"]);
  }
  if (lead?.row.status === "lost" || lead?.row.status === "handed_partner") {
    return rejected(409, "request_not_allowed", "Лид в отказе: заявку создать нельзя.");
  }
  if (lead && !lead.consent) {
    if (!body.consent) {
      return rejected(
        422,
        "handoff_no_consent",
        "Отметьте, как клиент дал согласие на обработку данных.",
      );
    }
    if (lead.row.channel === "telegram") {
      return rejected(
        409,
        "consent_via_bot",
        "Клиент из Telegram даёт согласие в боте — попросите его там.",
      );
    }
  }
  const contact = body.contact;
  const leadTelegram = lead?.row.channel === "telegram" && contact.use_lead_telegram === true;
  if (!contact.contact_id && !contact.phone && !contact.email && !leadTelegram) {
    return rejected(
      422,
      "contact_channel_required",
      "Укажите телефон, почту или Telegram контакта.",
      ["contact"],
    );
  }
  return null;
}

/** Карточка лида по диалогу набора моков «Ждут ответа» — для номеров, которых нет в списке лидов (ЛИД-3: карточка одна). */
function cardFromDialog(number: string): LeadCard | null {
  const found = readMessages().leads.find((l) => l.item.lead === number.toUpperCase());
  if (!found) return null;
  const c = found.card;
  return {
    lead: c.lead,
    name: c.name,
    status: c.client_in_erp ? "client" : "dialog",
    channel: c.channel,
    language: c.language,
    assigned: c.assigned,
    contacts: c.contacts,
    reply_via: c.reply_via,
    reply_blocked: c.reply_blocked,
    consent: { given_at: c.consent_given_at, method: null },
    facts: c.facts,
    need: c.request,
    ...(c.letter ? { letter: c.letter } : {}),
    interest: c.facts.interest,
    handoff: c.handoff,
    last_messages: [],
    client: null,
    client_contact: null,
    confirmation: null,
    first_response: { due_at: null, overdue: false },
    invitation: null,
    my: leadAccessFor(c.assigned),
  };
}

/** «Взять» в строке — ответ CRM: свободный лид, мой лид с открытой передачей бота, лид коллеги — по праву «Чужие лиды». */
function rowTake(row: LeadRow): boolean {
  const mine = row.assigned?.id === currentActor()?.id;
  const override = leadAccessFor(row.assigned, "manager").take && row.assigned !== null && !mine;
  return row.assigned === null || (mine && row.handoff_open) || override;
}

function withTake(row: LeadRow): LeadRow {
  const take = rowTake(row);
  const notice =
    take && row.channel === "telegram" ? joinedNotice(currentActor()?.name ?? "") : null;
  return {
    ...row,
    take,
    take_notice: notice,
    take_asks_phone: take && row.channel === "telegram",
    hand_over: row.assigned === null || row.handoff_open,
    create_request: leadAccessFor(row.assigned).create_request === true,
  };
}

export const crmLeadsHandlers = [
  // «Люди» (PL-1): лиды, ещё не ставшие клиентами; проигранные — только с `closed=true`; значения контактов — по «Показать»
  http.get("*/api/v1/people/leads", ({ request }) => {
    const denied = guard("crm.leads", "read");
    if (denied) return denied;
    const closed = new URL(request.url).searchParams.get("closed") === "true";
    const items: PeopleLead[] = readLeads()
      .leads.filter(
        ({ row }) =>
          row.status !== "client" &&
          (closed || (row.status !== "lost" && row.status !== "handed_partner")),
      )
      .filter(({ row }) => row.channel !== "cabinet")
      .map(({ row, card }) => ({
        lead: row.lead,
        name: row.name,
        company: card.contacts.company,
        status: row.status,
        channel: row.channel,
        language: row.language,
        assigned: row.assigned,
        need: row.need,
        has_phone: card.contacts.phone !== null,
        has_email: card.contacts.email !== null,
        has_telegram: card.contacts.telegram !== null,
      }));
    return HttpResponse.json({ items, total: items.length });
  }),
  http.post("*/api/v1/people/leads/:lead/reveal", ({ params }) => {
    const denied = guard("crm.leads", "read");
    if (denied) return denied;
    const found = findLead(readLeads(), String(params.lead));
    if (!found) return leadNotFound();
    const body: PeopleLeadContacts = {
      lead: found.row.lead,
      phone: found.card.contacts.phone,
      email: found.card.contacts.email,
      telegram: found.card.contacts.telegram
        ? `@${found.card.contacts.telegram.replace(/^@/, "")}`
        : null,
    };
    return HttpResponse.json(body);
  }),
  // ЛИД-2: числа видов считает тот же `inView`, что и список, — число у вида равно длине его списка.
  http.get("*/api/v1/crm/leads/view-counts", () => {
    const denied = guard("crm.leads", "read");
    if (denied) return denied;
    const me = currentActor()?.id;
    const rows = openLeadRows();
    const counts: LeadViewCounts = {
      waiting: 0,
      mine: 0,
      unassigned: 0,
      overdue: 0,
      all: 0,
      closed: 0,
      team: null,
    };
    for (const view of Object.keys(counts) as (keyof LeadViewCounts)[]) {
      // «Команда» — только у держателя зоны (ЛИД-4): без зоны число `null`
      if (view === "team" && teamOf(me) === null) continue;
      counts[view] = rows.filter((row) => inLeadView(row, view, me)).length;
    }
    return HttpResponse.json(counts);
  }),
  http.get("*/api/v1/crm/leads", ({ request }) => {
    const denied = guard("crm.leads", "read");
    if (denied) return denied;
    const url = new URL(request.url);
    const tab = url.searchParams.get("tab") ?? "all";
    const view = (url.searchParams.get("view") ?? "all") as keyof LeadViewCounts;
    const owner = url.searchParams.get("owner");
    const q = (url.searchParams.get("q") ?? "").trim().toLowerCase();
    const channel = url.searchParams.get("channel");
    const offset = Number(url.searchParams.get("offset") ?? "0");
    const limit = Number(url.searchParams.get("limit") ?? "50");
    const me = currentActor()?.id;
    const rows = openLeadRows()
      .filter((row) => inLeadView(row, view, me))
      .filter((row) => tab === "all" || row.status === tab)
      .filter(
        (row) =>
          !owner ||
          (owner === "none" ? !row.assigned : owner === "me" ? row.assigned?.id === me : false),
      )
      .filter((row) => !channel || row.channel === channel)
      .filter(
        (row) =>
          !q || row.name.toLowerCase().includes(q) || (row.need ?? "").toLowerCase().includes(q),
      )
      .sort((a, b) => (b.last_message_at ?? "").localeCompare(a.last_message_at ?? ""));
    // Порядок щелчком по шапке (Х-15): `last_message` по возрастанию, `-last_message` по убыванию; без времени — в конце
    const sort = url.searchParams.get("sort");
    if (sort === "last_message" || sort === "-last_message") {
      const withTime = rows.filter((row) => row.last_message_at);
      const without = rows.filter((row) => !row.last_message_at);
      withTime.sort((a, b) => (a.last_message_at ?? "").localeCompare(b.last_message_at ?? ""));
      if (sort.startsWith("-")) withTime.reverse();
      rows.splice(0, rows.length, ...withTime, ...without);
    }
    const page: LeadPage = {
      items: rows.slice(offset, offset + limit).map((row) => withTake(row)),
      total: rows.length,
    };
    return HttpResponse.json(page);
  }),

  // «Создать · Лид» (план 2026-11-12 п. 0.1): как CRM — нужен контакт по каналу, дубль по телефону или почте — 409.
  http.post("*/api/v1/crm/leads", async ({ request }) => {
    const denied = guard("crm.leads", "full");
    if (denied) return denied;
    const body = (await request.json()) as LeadIn;
    const phone = body.phone?.replace(/[^\d+]/g, "") || null;
    const email = body.email?.trim().toLowerCase() || null;
    const missing =
      body.source === "phone" && !phone
        ? "phone"
        : body.source === "email" && !email
          ? "email"
          : !phone && !email
            ? "phone"
            : null;
    if (missing) return rejected(422, "contact_required", "Укажите телефон или почту.", [missing]);
    // CRM проверяет почтовый домен (DNS): такого домена нет — 422 по полю «почта».
    if (email?.endsWith(".invalid")) {
      return rejected(422, "invalid_email", "Такого почтового домена нет.", ["email"], {
        domain_missing: true,
      });
    }
    const state = readLeads();
    const same = state.leads.find(
      (l) =>
        (phone && l.card.contacts.phone?.replace(/[^\d+]/g, "") === phone) ||
        (email && l.card.contacts.email?.toLowerCase() === email),
    );
    if (same) {
      return failure(409, "CONFLICT", "Лид с этим контактом уже есть.", "crm", {
        reason: "lead_exists",
        lead: same.row.lead,
        fields: [phone && same.card.contacts.phone ? "phone" : "email"],
      });
    }
    const id = Math.max(0, ...state.leads.map((l) => Number(l.row.lead.slice(2)))) + 1;
    const actor = currentActor();
    const created = buildLead(Date.now(), {
      id,
      name: body.name,
      status: "dialog",
      channel: body.source,
      need: body.need ?? null,
      minutes: 0,
      consent: false,
      ...(phone ? { phone } : {}),
      ...(email ? { email } : {}),
      ...(body.company ? { company: body.company } : {}),
      ...(actor
        ? { assigned: { id: actor.id, name: actor.name, initials: initialsOf(actor.name) } }
        : {}),
    });
    state.leads.unshift(created);
    writeLeads(state);
    const out: LeadCreated = { lead: created.row.lead };
    return HttpResponse.json(out, { status: 201 });
  }),

  // ЛИД-ФАЙЛ-1: файл клиента к только что заведённому лиду; флаг `rt-pf-mock-lead-file-down` — CRM не приняла файл (503)
  http.post("*/api/v1/crm/leads/:lead/files", async ({ request, params }) => {
    const denied = guard("crm.leads", "full");
    if (denied) return denied;
    if (mockFlag(MOCK_LEAD_FILE_DOWN_KEY)) {
      return failure(503, "BACKEND_UNAVAILABLE", "CRM не ответила.", "crm", { reason: "timeout" });
    }
    const file = await parseUploadedFile(request);
    if (file === null) {
      return failure(422, "VALIDATION_FAILED", "Файл нужно передать формой multipart.", "bff", {
        fields: ["file"],
      });
    }
    const number = String(params["lead"]).toUpperCase();
    // Как CRM: файл ложится в переписку лида сообщением клиента (у лида, чья переписка есть в моках)
    const state = readMessages();
    const row = state.leads.find((l) => l.item.lead === number);
    let message = 9001;
    if (row) {
      state.nextId += 1;
      message = state.nextId;
      row.messages.push({
        id: message,
        author: "lead",
        author_name: null,
        text: "",
        created_at: new Date().toISOString(),
        attachments: [
          {
            index: 0,
            name: file.name,
            mime: file.type || "application/pdf",
            size: file.size,
            url: `/api/v1/crm/messages/${number}/attachments/${String(message)}/0`,
          },
        ],
        delivery: null,
        channel: "staff",
        context: null,
      });
      writeMessages(state);
    }
    const out: LeadFileAttached = { lead: number, message };
    return HttpResponse.json(out, { status: 201 });
  }),

  // КАН-4: просьба о номере — канал выбрал клиент; номер известен — ничего не уходит
  http.post("*/api/v1/crm/messages/:lead/request-phone", ({ params }) => {
    const denied = guard("crm.leads", "full");
    if (denied) return denied;
    const state = readLeads();
    const lead = findLead(state, String(params["lead"]));
    if (!lead) return leadNotFound();
    if (lead.card.contacts.phone) {
      return HttpResponse.json({ sent: false, channel: null, reason: "phone_known" });
    }
    if (lead.card.phone_requested_at) {
      return HttpResponse.json({ sent: false, channel: null, reason: "recent" });
    }
    // как CRM: канал ответа не определён (нет согласия, адрес не доставляет) — просить некуда
    if (!lead.card.reply_via) {
      return rejected(409, "no_reply_channel", "Отвечать некуда.", undefined, {
        blocked: lead.card.reply_blocked,
      });
    }
    // как CRM (`phone_request.py`): пишем только в канал решения (`reply_via`), а не в выбор клиента; кабинет просьбы не несёт
    const via = lead.card.reply_via;
    if (via !== "telegram" && via !== "email") {
      return rejected(409, "no_reply_channel", "Отвечать некуда.", undefined, {
        blocked: lead.card.reply_blocked,
      });
    }
    const channel = via;
    lead.card.phone_requested_at = new Date().toISOString();
    writeLeads(state);
    return HttpResponse.json({ sent: true, channel, reason: null });
  }),

  // КАН-5: подписанная ссылка на бота (в моках — выдуманная)
  http.post("*/api/v1/crm/messages/:lead/bot-link", ({ params }) => {
    const denied = guard("crm.leads", "full");
    if (denied) return denied;
    if (!findLead(readLeads(), String(params["lead"]))) return leadNotFound();
    return HttpResponse.json({ url: "https://t.me/demo_bot?start=lead_demo" });
  }),

  http.get("*/api/v1/crm/leads/:lead", ({ params }) => {
    const denied = guard("crm.leads", "read");
    if (denied) return denied;
    const lead = findLead(readLeads(), String(params["lead"]));
    if (!lead) {
      // Диалоги из «Ждут ответа» живут в своём наборе моков; в CRM это те же лиды, карточка у них одна (ЛИД-3)
      const fromDialog = cardFromDialog(String(params["lead"]));
      return fromDialog ? HttpResponse.json(fromDialog) : leadNotFound();
    }
    const client = lead.card.client;
    // Канал ответа решает CRM и для списка лидов, и для диалога — в моках он живёт в наборе диалогов (ЛИД-3: карточка одна)
    const dialog = readMessages().leads.find((l) => l.item.lead === lead.row.lead)?.card;
    const card = {
      ...lead.card,
      ...(dialog ? { reply_via: dialog.reply_via, reply_blocked: dialog.reply_blocked } : {}),
      my: leadAccessFor(lead.card.assigned, dialog?.owner_mode ?? "manager"),
    };
    return HttpResponse.json(
      client
        ? { ...card, client: { ...client, do_not_work: markOf(String(1000 + client.id)) } }
        : card,
    );
  }),

  http.get("*/api/v1/crm/clients", ({ request }) => {
    const denied = guard("crm.clients", "read");
    if (denied) return denied;
    const query = new URL(request.url).searchParams;
    return HttpResponse.json({ items: mockClientRows(query.get("test"), query.get("q")) });
  }),

  http.get("*/api/v1/crm/clients/:id", ({ params }) => {
    const denied = guard("crm.clients", "read");
    if (denied) return denied;
    const client = readLeads().clients.find((c) => c.id === Number(params["id"]));
    return client
      ? HttpResponse.json({
          ...client,
          // PTY-16: данные человека у переданного клиента — из учёта (правки карточки контрагента)
          contacts: client.contacts.map((contact) => ({
            ...contact,
            ...erpValuesOf(String(contact.id)),
          })),
          do_not_work: markOf(String(1000 + client.id)),
          is_test: isTest(String(1000 + client.id)),
        })
      : clientNotFound();
  }),

  http.post("*/api/v1/crm/clients/:id/invitation", async ({ request, params }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const state = readLeads();
    const client = state.clients.find((c) => c.id === Number(params["id"]));
    if (!client) return clientNotFound();
    const body = (await request.json()) as InvitationResendIn;
    const via =
      body.channel === "both" ? (["email", "telegram"] as const) : ([body.channel] as const);
    const contact =
      client.contacts.find((c) => c.id === body.contact_id) ??
      client.contacts.find((c) => c.is_primary) ??
      client.contacts[0];
    const reachable = via.filter((channel) => contact?.channels.includes(channel));
    // Канал недоступен — итог `failed` словами, не ошибка запроса (как в CRM). Ушедшее — «в очереди»: письмо ждёт
    // почтовый сервис, Telegram — бота; итог карточка покажет позже (B-MAIL-1).
    const invitation: ClientInvitation = {
      status: reachable.length ? "queued" : "failed",
      channel: body.channel,
      sent_via: [...reachable],
      sent_at: null,
      contact_name: contact?.name ?? null,
      error_text: reachable.length ? null : "У контакта нет такого канала связи.",
      available_channels: ["email", "telegram", "both"],
      suggested_channel: client.invitation?.suggested_channel ?? "email",
      can_resend: true,
      // письмо ушло — ссылку можно погасить («Отозвать приглашение»)
      can_revoke: reachable.includes("email"),
      revoked_at: null,
    };
    client.invitation = invitation;
    writeLeads(state);
    return HttpResponse.json(invitation);
  }),

  // INVITE-REVOKE: ссылка и код письма гасятся; уже вошедшего это не касается (в моке — клиент «в кабинете» входил сам)
  http.post("*/api/v1/crm/clients/:id/invitation/revoke", ({ params }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const state = readLeads();
    const client = state.clients.find((c) => c.id === Number(params["id"]));
    if (!client) return clientNotFound();
    if (!client.invitation?.can_revoke) {
      return rejected(409, "invite_not_active", "Отзывать нечего.");
    }
    client.invitation = {
      ...client.invitation,
      can_revoke: false,
      revoked_at: new Date().toISOString(),
    };
    writeLeads(state);
    return HttpResponse.json(client.invitation);
  }),

  // CP-ADD-PERSON: «Добавить человека» — как CRM: совпал телефон или почта с контактом компании — 409 с найденным
  http.post("*/api/v1/crm/clients/:id/contacts", async ({ request, params }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const state = readLeads();
    const client = state.clients.find((c) => c.id === Number(params["id"]));
    if (!client) return clientNotFound();
    const body = (await request.json()) as ClientContactIn;
    const digits = (v: string | null | undefined) =>
      (v ?? "").replace(/\D/g, "").replace(/^00/, "");
    const phone = digits(body.phone);
    const email = (body.email ?? "").trim().toLowerCase();
    const known = body.new_person
      ? undefined
      : client.contacts.find(
          (c) =>
            (phone !== "" && digits(c.phone) === phone) ||
            (email !== "" && (c.email ?? "").toLowerCase() === email),
        );
    if (known) {
      return rejected(409, "contact_matches_existing", "Контакт уже есть в компании.", undefined, {
        contact_id: known.id,
        contact_name: known.name,
        contact_channel:
          email !== "" && (known.email ?? "").toLowerCase() === email ? "email" : "phone",
      });
    }
    // Как CRM: одна почта — один контакт, «другой человек» с занятой почтой отказ получает
    if (email !== "" && client.contacts.some((c) => (c.email ?? "").toLowerCase() === email)) {
      return rejected(409, "email_taken", "Этот адрес уже у другого контакта.");
    }
    const id = client.id * 10 + client.contacts.length + 1;
    client.contacts.push({
      id,
      name: body.full_name,
      position: body.position ?? null,
      phone: body.phone ?? null,
      email: body.email ?? null,
      telegram: null,
      channels: [
        ...(body.phone ? (["phone"] as const) : []),
        ...(body.email ? (["email"] as const) : []),
      ],
      preferred_channel: body.email ? "email" : null,
      is_primary: client.contacts.length === 0,
    });
    writeLeads(state);
    return HttpResponse.json({ id }, { status: 201 });
  }),

  // CP-ADD-PERSON: «Добавить в контакты» из переписки — имя и канал берутся из лида
  http.post("*/api/v1/crm/clients/:id/contacts/from-lead/:lead", ({ params }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const state = readLeads();
    const client = state.clients.find((c) => c.id === Number(params["id"]));
    if (!client) return clientNotFound();
    const link = client.leads.find((l) => l.lead === String(params["lead"]));
    if (!link) return leadNotFound();
    if (link.contact !== null) return HttpResponse.json({ id: link.contact }, { status: 201 });
    const id = client.id * 10 + client.contacts.length + 1;
    client.contacts.push({
      id,
      name: link.name,
      position: null,
      phone: "+998 90 000-00-18",
      email: null,
      telegram: null,
      channels: ["phone"],
      preferred_channel: null,
      is_primary: client.contacts.length === 0,
    });
    link.contact = id;
    link.can_add_contact = false;
    writeLeads(state);
    return HttpResponse.json({ id }, { status: 201 });
  }),

  // PART-CRM: решение менеджера по партнёру ERP, похожему на клиента
  http.post("*/api/v1/crm/clients/:id/partner-requests/:request/confirm", ({ params }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const state = readLeads();
    const client = state.clients.find((c) => c.id === Number(params["id"]));
    const found = client?.partner_requests.find((r) => r.id === Number(params["request"]));
    if (!client || !found) return clientNotFound();
    client.partner_requests = client.partner_requests.filter((r) => r.id !== found.id);
    client.in_erp = true;
    writeLeads(state);
    return HttpResponse.json({ client_id: client.id });
  }),

  http.post("*/api/v1/crm/clients/:id/partner-requests/:request/decline", ({ params }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const state = readLeads();
    const client = state.clients.find((c) => c.id === Number(params["id"]));
    const found = client?.partner_requests.find((r) => r.id === Number(params["request"]));
    if (!client || !found) return clientNotFound();
    client.partner_requests = client.partner_requests.filter((r) => r.id !== found.id);
    state.nextClient += 1;
    state.clients.push({
      id: state.nextClient,
      name: found.company_name,
      inn: null,
      segment: null,
      in_erp: true,
      in_cabinet: false,
      handoff: { status: "done", error: null },
      contacts: [],
      leads: [],
      requests: [],
      documents: [],
      invitation: null,
      partner_requests: [],
      sources: { contacts: "ok", requests: "ok", documents: "ok" },
    });
    writeLeads(state);
    return HttpResponse.json({ client_id: state.nextClient });
  }),

  // РЕЗ-1: режим «Резолюция перед расчётом» — из настройки компании мока
  http.get("*/api/v1/crm/requests/resolution", () => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const notReady = mockFlag("rt-pf-mock-intake-not-ready");
    return HttpResponse.json({
      mode: readCompanyMock().quote.request_resolution,
      ready: !notReady,
      reason: notReady ? "no_crm_mapping" : null,
    });
  }),

  // OUTBOX-INVITE-2: получатель приглашения так, как его считает CRM — основной контакт клиента; Telegram у него есть,
  // если он привязан к контакту или его лид пишет из Telegram (аккаунт лида, даже без @имени)
  http.post("*/api/v1/crm/requests/invite-target", async ({ request }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const body = (await request.json()) as InviteTargetIn;
    const state = readLeads();
    const lead = findLead(state, body.lead);
    if (body.lead && !lead) return leadNotFound();
    const clientId = body.client_id ?? lead?.row.client_id;
    const client = clientId ? state.clients.find((c) => c.id === clientId) : undefined;
    if (client?.in_erp) {
      const none: InviteTargetView = {
        applies: false,
        name: null,
        email: null,
        telegram: null,
        channel: null,
      };
      return HttpResponse.json(none);
    }
    const primary = client?.contacts.find((c) => c.is_primary) ?? client?.contacts[0];
    const leadWrites = lead?.row.channel === "telegram";
    const email = (primary ? primary.email : body.contact.email)?.trim() || null;
    const hasTelegram = (primary?.channels.includes("telegram") ?? false) || leadWrites;
    const handle = lead?.card.contacts.telegram?.replace(/^@/, "") || null;
    const preferred = primary?.preferred_channel;
    const channel: InviteTargetView["channel"] =
      email === null && !hasTelegram
        ? null
        : preferred === "email" || preferred === "telegram" || preferred === "both"
          ? preferred
          : email !== null && hasTelegram
            ? "both"
            : email !== null
              ? "email"
              : "telegram";
    const view: InviteTargetView = {
      applies: true,
      name: primary?.name ?? body.contact.full_name ?? null,
      email,
      telegram: hasTelegram && handle ? `@${handle}` : null,
      channel,
    };
    return HttpResponse.json(view);
  }),

  http.post("*/api/v1/crm/requests", async ({ request }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const body = (await request.json()) as RequestFormIn;
    const state = readLeads();
    const repeat = state.keys[body.request_key];
    if (repeat !== undefined) {
      const client = state.clients.find((c) => c.requests.some((r) => r.deal === repeat));
      const row = client?.requests.find((r) => r.deal === repeat);
      if (client && row) {
        const again: RequestCreatedView = {
          client_id: client.id,
          deal: repeat,
          lead: body.lead ?? null,
          created: false,
          transfer: row.transfer ?? "done",
        };
        return HttpResponse.json(again);
      }
    }
    const lead = findLead(state, body.lead);
    if (body.lead && !lead) return leadNotFound();
    const invalid = validateRequest(body, lead);
    if (invalid) return invalid;

    let client: ClientCard | undefined;
    const clientId = body.client_id ?? lead?.row.client_id;
    if (clientId) {
      client = state.clients.find((c) => c.id === clientId);
      if (!client) return clientNotFound();
    } else {
      state.nextClient += 1;
      client = {
        id: state.nextClient,
        name: body.company?.name ?? lead?.card.contacts.company ?? lead?.row.name ?? "Новый клиент",
        inn: body.company?.inn ?? null,
        segment: null,
        in_erp: false,
        in_cabinet: false,
        handoff: { status: "pending", error: null },
        contacts: [],
        leads: [],
        requests: [],
        documents: [],
        invitation: null,
        partner_requests: [],
        sources: { contacts: "ok", requests: "ok", documents: "ok" },
      };
      state.clients.push(client);
    }
    if (!body.contact.contact_id && !body.contact.new_person && client.contacts.length > 0) {
      // Как CRM: человек уже контакт компании (телефон по цифрам, почта без регистра) — 409 с этим контактом.
      const digits = (v: string | null | undefined) =>
        (v ?? "").replace(/\D/g, "").replace(/^00/, "");
      const phone = digits(body.contact.phone);
      const email = (body.contact.email ?? "").trim().toLowerCase();
      const known = client.contacts.find(
        (c) =>
          (phone !== "" && digits(c.phone) === phone) ||
          (email !== "" && (c.email ?? "").toLowerCase() === email),
      );
      if (known) {
        return rejected(
          409,
          "contact_matches_existing",
          "Контакт уже есть в компании.",
          undefined,
          {
            contact_id: known.id,
            contact_name: known.name,
            contact_channel:
              email !== "" && (known.email ?? "").toLowerCase() === email ? "email" : "phone",
          },
        );
      }
    }
    if (!body.contact.contact_id && body.contact.full_name) {
      const telegram = body.contact.use_lead_telegram
        ? (lead?.card.contacts.telegram ?? null)
        : null;
      const channels = [
        ...(telegram ? (["telegram"] as const) : []),
        ...(body.contact.phone ? (["phone"] as const) : []),
        ...(body.contact.email ? (["email"] as const) : []),
      ];
      client.contacts.push({
        id: client.id * 10 + client.contacts.length + 1,
        name: body.contact.full_name,
        position: body.contact.position ?? null,
        phone: body.contact.phone ?? null,
        email: body.contact.email ?? null,
        telegram,
        channels,
        preferred_channel: telegram ? "telegram" : body.contact.email ? "email" : null,
        is_primary: client.contacts.length === 0,
      });
    }

    // Упрощение мока: передача в ERP завершается сразу (в CRM — фоновая задача и событие шины). ERP «упала» — флаг
    // `rt-pf-mock-erp-down`: заявка остаётся без номера с `transfer: failed`, её поднимает «Повторить».
    const erpDown = mockFlag(MOCK_ERP_DOWN_KEY);
    state.nextDeal += 1;
    const now = new Date().toISOString();
    const row: ClientRequestRow = {
      deal: state.nextDeal,
      number: erpDown ? null : nextNumber(state),
      title: `Заявка: ${client.name}`,
      summary: body.summary,
      step: "REQUEST",
      project: false,
      client_sees: "in_work",
      cabinet_status: "new",
      urgency: body.urgency,
      transfer: erpDown ? "failed" : "done",
      transfer_error: erpDown ? "erp_unavailable" : null,
      created_at: now,
      letter_file_id: body.letter_file_id,
    };
    client.requests.unshift(row);
    if (!erpDown) {
      client.in_erp = true;
      // как и передача в ERP — упрощение: партнёр ERP заведён, а клиент в кабинете (факт ERP, GUEST-TRUTH)
      client.in_cabinet = true;
      client.handoff = { status: "done", error: null };
    }
    if (lead) {
      lead.row.status = "client";
      lead.row.client_id = client.id;
      lead.card.status = "client";
      lead.card.client = { id: client.id, name: client.name, inn: client.inn };
      // КЛИЕНТ-1: карточка лида знает свою заявку (как BFF по сделкам клиента)
      lead.card.request = { deal: row.deal, number: row.number, transfer: row.transfer };
      if (!client.leads.some((l) => l.lead === lead.row.lead)) {
        client.leads.push({
          lead: lead.row.lead,
          name: lead.row.name,
          status: "client",
          last_message_at: lead.row.last_message_at,
          contact: null,
          can_add_contact: false,
        });
      }
    }
    state.keys[body.request_key] = row.deal;
    writeLeads(state);
    const created: RequestCreatedView = {
      client_id: client.id,
      deal: row.deal,
      lead: lead?.row.lead ?? null,
      created: true,
      transfer: erpDown ? "failed" : "done",
    };
    return HttpResponse.json(created, { status: 201 });
  }),

  // ЛП-1: «Кто это?» → «Партнёр». Как CRM: повтор по лиду — первая заявка (200), лид закрыт исходом «передан как партнёр»;
  // «учёт не отвечает» (тот же флаг, что у заявки клиента) — 503, лид не тронут.
  http.post("*/api/v1/crm/leads/:lead/partner", async ({ request, params }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const body = (await request.json()) as PartnerHandoffIn;
    const state = readLeads();
    const lead = findLead(state, String(params["lead"]));
    if (!lead) return leadNotFound();
    const key = `partner:${lead.row.lead}`;
    const known = state.keys[key];
    if (known !== undefined) {
      const again: PartnerHandoffView = { lead: lead.row.lead, application: known, created: false };
      return HttpResponse.json(again);
    }
    if (lead.row.status === "lost") {
      return rejected(409, "request_not_allowed", "Лид уже закрыт.");
    }
    if (mockFlag(MOCK_ERP_DOWN_KEY)) {
      return failure(503, "BACKEND_UNAVAILABLE", "Учёт не отвечает.", "erp", {
        reason: "erp_unavailable",
      });
    }
    // Почта не обязательна (ПК-1); если указана, проверяется как в ERP (Django): с чужим форматом заявка не уходит
    if (body.email && !/^[^@\s]+@[^@\s]+\.[a-z0-9-]{2,}$/i.test(body.email)) {
      return rejected(422, "invalid_email", "Проверьте адрес почты.", ["email"]);
    }
    const application =
      7000 + Object.keys(state.keys).filter((k) => k.startsWith("partner:")).length + 1;
    state.keys[key] = application;
    lead.row.status = "lost";
    lead.card.status = "lost";
    lead.card.partner_application = application;
    writeLeads(state);
    const created: PartnerHandoffView = { lead: lead.row.lead, application, created: true };
    return HttpResponse.json(created, { status: 201 });
  }),

  http.post("*/api/v1/crm/requests/:deal/retry", ({ params }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const deal = Number(params["deal"]);
    const state = readLeads();
    const client = state.clients.find((c) => c.requests.some((r) => r.deal === deal));
    const row = client?.requests.find((r) => r.deal === deal);
    if (!client || !row) return failure(404, "NOT_FOUND", "Заявка не найдена.", "crm");
    if (row.transfer !== "failed") {
      return rejected(409, "request_not_failed", "Заявка уже передана в ERP.");
    }
    row.transfer = "done";
    row.transfer_error = null;
    row.number = nextNumber(state);
    client.in_erp = true;
    client.handoff = { status: "done", error: null };
    writeLeads(state);
    const retried: RequestRetriedView = { deal, client_id: client.id, transfer: "done" };
    return HttpResponse.json(retried);
  }),

  http.post("*/api/v1/crm/request-files", async ({ request }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const file = await parseUploadedFile(request);
    if (file === null) {
      return failure(422, "VALIDATION_FAILED", "Файл нужно передать формой multipart.", "bff", {
        fields: ["file"],
      });
    }
    if (file.size > MAX_UPLOAD) {
      return failure(413, "PAYLOAD_TOO_LARGE", "Файл больше 25 МБ.", "bff", {
        max_bytes: MAX_UPLOAD,
      });
    }
    if (!ALLOWED_TYPES.test(file.type) && !ALLOWED_EXTENSIONS.test(file.name)) {
      return failure(
        415,
        "UNSUPPORTED_MEDIA_TYPE",
        "Допустимы PDF, изображения и документы Office.",
        "bff",
      );
    }
    const stored: EdsFile = {
      id: crypto.randomUUID(),
      name: file.name,
      content_type: file.type || "application/octet-stream",
      size: file.size,
    };
    return HttpResponse.json(stored, { status: 201 });
  }),

  http.post("*/api/v1/crm/request-files/from-message", async ({ request }) => {
    const denied = guard("crm.leads", "read") ?? guard("crm.clients", "full");
    if (denied) return denied;
    const body = (await request.json()) as RequestFileFromMessageIn;
    if (!body.lead)
      return failure(422, "VALIDATION_FAILED", "Укажите сообщение лида.", "bff", {
        fields: ["lead"],
      });
    const stored: EdsFile = {
      id: crypto.randomUUID(),
      name: "письмо-директору.pdf",
      content_type: "application/pdf",
      size: 184_320,
    };
    return HttpResponse.json(stored, { status: 201 });
  }),
];

/**
 * Записка о звонке (СЦ-6): как BFF — лид только со звонка и только при согласии (в CRM или отмеченном в форме), без лида —
 * по полям формы. Мок отдаёт готовую записку сразу (в EDS она строится секунды); флаг `rt-pf-mock-no-letterhead` —
 * отвечает 409 `letterhead_missing`.
 */
export const MOCK_NOTE_NO_LETTERHEAD_KEY = "rt-pf-mock-no-letterhead";
const NOTE_FILE = (name: string): EdsFile => ({
  id: crypto.randomUUID(),
  name,
  content_type: "application/pdf",
  size: 41_200,
});
const notes = new Map<string, CallNoteView>();

export const callNoteHandlers = [
  http.post("*/api/v1/crm/request-files/call-note", async ({ request }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const body = (await request.json()) as RequestCallNoteIn;
    let name = `Записка о звонке ${new Date().toISOString().slice(0, 10)}.pdf`;
    if (body.lead) {
      const lead = findLead(readLeads(), body.lead);
      if (!lead) return failure(404, "NOT_FOUND", "Лид не найден.", "crm");
      if (lead.card.consent.given_at === null && !body.consent) {
        return rejected(409, "call_note_no_consent", "Нет согласия клиента.");
      }
      name = `${lead.card.channel === "phone" ? "Записка о звонке" : "Записка о запросе"} ${lead.row.lead}.pdf`;
    } else if (!body.caller) {
      return rejected(422, "caller_required", "Укажите, кто звонил.", ["caller"]);
    }
    if (mockFlag(MOCK_NOTE_NO_LETTERHEAD_KEY)) {
      return rejected(409, "letterhead_missing", "Бланк компании не настроен.");
    }
    const id = crypto.randomUUID();
    const ready: CallNoteView = { id, status: "ready", error: null, file: NOTE_FILE(name) };
    notes.set(id, ready);
    return HttpResponse.json(ready, { status: 202 });
  }),

  http.get("*/api/v1/crm/request-files/call-note/:note", ({ params }) => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    const note = notes.get(String(params["note"]));
    if (!note) return failure(404, "NOT_FOUND", "Записка не найдена.", "eds");
    return HttpResponse.json(note);
  }),

  http.get("*/api/v1/crm/request-files/:file", () => {
    const denied = guard("crm.clients", "full");
    if (denied) return denied;
    return new HttpResponse("%PDF-1.4 demo", {
      headers: {
        "content-type": "application/octet-stream",
        "content-disposition":
          "attachment; filename*=UTF-8''%D0%97%D0%B0%D0%BF%D0%B8%D1%81%D0%BA%D0%B0.pdf",
      },
    });
  }),
];
