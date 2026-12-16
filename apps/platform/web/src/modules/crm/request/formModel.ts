import { ApiError } from "../../../shared/api/errors";
import type {
  ClientContactView,
  PartnerHint,
  RequestFormIn,
  RequestFormInConsentMethod,
  RequestFormInUrgency,
} from "../../../shared/api/generated/model";
import type { PickedCompany } from "../../../shared/ui/pickers";

/** Письмо на имя директора: файл уходит в EDS сразу после выбора, в заявку — только id готового файла. */
export interface LetterFile {
  name: string;
  status: "uploading" | "done" | "error";
  id?: string;
  error?: string;
  /** Файл — записка о звонке, собранная системой (СЦ-6): «Открыть» и «Заменить файлом» вместо загрузки */
  kind?: "call_note";
}

/** Поля формы «Создать заявку» (SPEC-v3 §3.1 шаг 2). Пустая строка — поле не заполнено. */
export interface RequestFormState {
  /** Клиент CRM: заданный формой (лид, карточка клиента) или клиент выбранной компании; `null` — клиента ещё нет */
  clientId: number | null;
  clientName: string | null;
  /** Компания из поля выбора (ЕД-6): любой контрагент; без клиента CRM заявка делает её клиентом по названию и ИНН */
  company: PickedCompany | null;
  /** Контакт клиента; `null` — новый контакт из полей ниже */
  contactId: number | null;
  fullName: string;
  position: string;
  phone: string;
  email: string;
  /** Telegram лида — канал нового контакта */
  useLeadTelegram: boolean;
  /** Контакт компании, который узнал сервер (409 `contact_matches_existing`): форма его только показывает, не ищет */
  matched: { id: number; name: string; channel: string } | null;
  /** «Это другой человек»: сотрудник сам выбрал создать новый контакт при совпадении */
  newPerson: boolean;
  summary: string;
  urgency: RequestFormInUrgency;
  letter: LetterFile | null;
  /** Согласие получено вне бота (телефон, письмо, бумага) — только для лида без согласия и не из Telegram */
  consentMarked: boolean;
  consentMethod: RequestFormInConsentMethod;
  consentComment: string;
  /** «Пригласить в кабинет» (PARTNER-GUARD): `null` — выбора ещё нет, действует значение по умолчанию (`inviteDefault`) */
  invite?: boolean | null;
}

/** Откуда открыта форма: лид (с согласием или без) и/или клиент с его контактами. */
export interface RequestContext {
  lead: string | null;
  /** Канал лида (`telegram`, `web`, …); без лида — `null` */
  leadChannel: string | null;
  /** Telegram лида (имя без @), если он пишет из Telegram */
  leadTelegram: string | null;
  /** Согласие на данные уже есть (или форма из карточки клиента); `false` и без лида — компания без карточки клиента: отметку ставит сотрудник */
  consentGiven: boolean;
  /** Контакты выбранного клиента */
  contacts: readonly ClientContactView[];
  /** У компании отметка «Не работать»: новую заявку создать нельзя (Х-8, Б-6) */
  doNotWork?: boolean;
  /** Итог переключателя «Пригласить в кабинет»; нет — как включено */
  invite?: boolean;
  /** Канал, который сотрудник видел на шаге «Проверка» (OUTBOX-INVITE-2); уходит в теле как подтверждённый */
  inviteChannel?: InviteChannel | null;
}

/**
 * 409 `contact_channel_required` с `details.current_channel`: канал контакта сейчас. Отличается от
 * подтверждённого на «Проверке» — канал сменился; `null` — адреса нет (прежнее сообщение).
 */
export function inviteChannelChanged(error: unknown, sent: InviteChannel | null): boolean {
  if (!(error instanceof ApiError) || error.details["reason"] !== "contact_channel_required") {
    return false;
  }
  const current = error.details["current_channel"];
  return typeof current === "string" && current !== sent;
}

export type InviteChannel = "email" | "telegram" | "both";

/** Кому и куда уйдёт приглашение в кабинет — то, что показывает шаг «Проверка». */
export interface InviteTarget {
  name: string;
  email: string | null;
  /** Подпись Telegram (@имя), если известна; `null` — канал есть, имени нет */
  telegram: string | null;
  /** `null` — адреса нет: приглашение отправить некуда */
  via: InviteChannel | null;
}

/**
 * Получатель приглашения. У клиента с контактами приглашение передачи идёт основному контакту, канал — тот, что выбран
 * на нём, иначе всё, что у него есть (то же правило, что у CRM: `requested_channel`). Новый человек (лид или форма) —
 * его почта и Telegram лида, если отмечен.
 */
export function inviteTarget(input: {
  contacts: readonly ClientContactView[];
  newName: string;
  newEmail: string;
  leadTelegram: string | null;
  useLeadTelegram: boolean;
}): InviteTarget {
  const primary = input.contacts.find((c) => c.is_primary) ?? input.contacts[0];
  if (primary) {
    const email = primary.email?.trim() || null;
    const hasTelegram = primary.channels.includes("telegram");
    const preferred = primary.preferred_channel;
    const reach = email !== null || hasTelegram;
    const via: InviteChannel | null = !reach
      ? null
      : preferred === "email" || preferred === "telegram" || preferred === "both"
        ? preferred
        : email !== null && hasTelegram
          ? "both"
          : email !== null
            ? "email"
            : "telegram";
    return { name: primary.name, email, telegram: primary.telegram, via };
  }
  const email = input.newEmail.trim() || null;
  const telegram = input.useLeadTelegram && input.leadTelegram ? `@${input.leadTelegram}` : null;
  const via: InviteChannel | null =
    email !== null && telegram !== null
      ? "both"
      : email !== null
        ? "email"
        : telegram !== null
          ? "telegram"
          : null;
  return { name: input.newName.trim(), email, telegram, via };
}

export type RequestField =
  "company" | "contact" | "match" | "channel" | "summary" | "letter" | "consent";

/** Ключ текста ошибки `request:errors.*` по полю. */
export type RequestErrors = Partial<Record<RequestField, string>>;

export function emptyRequestForm(): RequestFormState {
  return {
    clientId: null,
    clientName: null,
    company: null,
    contactId: null,
    fullName: "",
    position: "",
    phone: "",
    email: "",
    useLeadTelegram: false,
    matched: null,
    newPerson: false,
    summary: "",
    urgency: "normal",
    letter: null,
    consentMarked: false,
    consentMethod: "phone",
    consentComment: "",
    invite: null,
  };
}

/**
 * Приглашение в кабинет по умолчанию (PARTNER-GUARD): включено для обычного нового клиента, выключено, когда компания уже
 * на пути партнёра (заявка на подключение, приглашён, поставщик). Выбор сотрудника важнее.
 */
export function inviteDefault(partnerHint: PartnerHint | null | undefined): boolean {
  return !partnerHint;
}

function consentNeeded(ctx: RequestContext): boolean {
  return !ctx.consentGiven;
}

/**
 * Проверка формы до отправки — те же правила, что в CRM (компания, контакт хотя бы с одним каналом, суть, согласие),
 * чтобы сотрудник видел их у поля, а не ответом сервера. Сервер всё равно проверяет сам.
 */
export function validateRequest(state: RequestFormState, ctx: RequestContext): RequestErrors {
  const errors: RequestErrors = {};
  if (ctx.doNotWork) errors.company = "do_not_work";
  else if (state.clientId === null) {
    if (!state.company) errors.company = "company";
  }
  if (state.contactId === null) {
    if (!state.fullName.trim()) errors.contact = "contact";
    const telegram = state.useLeadTelegram && ctx.leadTelegram !== null;
    if (!state.phone.trim() && !state.email.trim() && !telegram) errors.channel = "channel";
    // Сервер узнал человека среди контактов компании: пока сотрудник не выбрал, заявку не отправляем
    if (state.matched && !state.newPerson) errors.match = "contact_choice";
  } else {
    const contact = ctx.contacts.find((c) => c.id === state.contactId);
    // Контакт, который назвал сервер (компания без карточки в форме, клиент найден по ИНН или названию), в списке не ищем
    const named = state.matched?.id === state.contactId;
    if (!contact) {
      if (!named) errors.contact = "contact";
    } else if (contact.channels.length === 0) errors.channel = "contact_channel_required";
  }
  if (!state.summary.trim()) errors.summary = "summary";
  // Основание обязательно (план 0.4, FR-9): без письма или файла запроса заявка не создаётся.
  if (state.letter?.status === "error") errors.letter = "letter_failed";
  else if (state.letter?.status === "uploading") errors.letter = "letter_uploading";
  else if (!state.letter) {
    // Лид без согласия (кроме Telegram: там согласие даёт бот): записка соберётся после согласия — «Осталось» ведёт к нему,
    // а не к поиску файла.
    const noteWaitsConsent =
      ctx.leadChannel !== null &&
      ctx.leadChannel !== "telegram" &&
      !ctx.consentGiven &&
      !state.consentMarked;
    errors.letter = noteWaitsConsent ? "letter_call_consent" : "letter_required";
  }
  if (consentNeeded(ctx)) {
    if (ctx.leadChannel === "telegram") errors.consent = "consent_via_bot";
    else if (!state.consentMarked) errors.consent = "consent";
  }
  return errors;
}

function text(value: string): string | null {
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

/** Тело `POST /crm/requests`: ключ формы один на открытие, поэтому повтор после сбоя не создаст вторую заявку. */
export function toRequestPayload(
  state: RequestFormState,
  ctx: RequestContext,
  requestKey: string,
): RequestFormIn {
  const payload: RequestFormIn = {
    request_key: requestKey,
    contact:
      state.contactId !== null
        ? { contact_id: state.contactId }
        : {
            full_name: state.fullName.trim(),
            position: text(state.position),
            phone: text(state.phone),
            email: text(state.email),
            use_lead_telegram: ctx.leadTelegram !== null && state.useLeadTelegram,
            ...(state.newPerson ? { new_person: true } : {}),
          },
    summary: state.summary.trim(),
    urgency: state.urgency,
    letter_file_id: state.letter?.status === "done" && state.letter.id ? state.letter.id : "",
  };
  if (ctx.invite === false) payload.invite = false;
  else if (ctx.inviteChannel) payload.invite_channel = ctx.inviteChannel;
  if (ctx.lead) payload.lead = ctx.lead;
  if (state.clientId !== null) payload.client_id = state.clientId;
  else if (state.company) payload.company = { name: state.company.name, inn: state.company.inn };
  if (consentNeeded(ctx) && state.consentMarked) {
    payload.consent = { method: state.consentMethod, comment: text(state.consentComment) };
  }
  return payload;
}

/** Why the request note of a lead cannot be built yet: Telegram consent comes only from the bot, others - the Contact step. */
export function noteConsentBlock(
  leadChannel: string | null,
  consentPresent: boolean,
): "via_bot" | "mark" | null {
  if (consentPresent) return null;
  return leadChannel === "telegram" ? "via_bot" : "mark";
}
