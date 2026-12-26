import type { TFunction } from "i18next";

import { codeText } from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";
import type { HandoffFacts, MessageContext } from "../../../shared/api/generated/model";

const KNOWN_REASONS = new Set([
  "human_requested",
  "callback_requested",
  "price_or_contract_asked",
  "negative_sentiment",
  "complaint",
  "kb_gap_streak",
  "no_progress",
  "competitor_mentioned",
  "high_score",
  "qualifier_recommend",
  "document_not_found",
  "service_request",
  "attachment_received",
  "agent_unavailable",
  "stop_word",
  "handed_over",
  "cabinet_message",
]);
const KNOWN_CHANNELS = new Set(["telegram", "cabinet", "web", "email", "phone", "referral"]);

/** Причины передачи словами; неизвестный код CRM — «Другая причина», без сырого кода в интерфейсе. */
export function reasonLabels(t: TFunction, codes: readonly string[]): string[] {
  const words = codes.map((code) =>
    t(`messages:reasons.${KNOWN_REASONS.has(code) ? code : "other"}`),
  );
  return [...new Set(words)];
}

export function channelLabel(t: TFunction, channel: string): string {
  return t(`messages:channels.${KNOWN_CHANNELS.has(channel) ? channel : "other"}`);
}

/** Метка документа у сообщения из кабинета словами: «КП KP-2026-0042», «Счёт S-2026-0124» (CHAT-1). */
export function contextLabel(t: TFunction, context: MessageContext): string {
  return t(`messages:thread.context.${context.kind}`, { number: context.number });
}

/** Факты квалификации строками «подпись: значение»; пустые не показываются. */
export function factRows(t: TFunction, facts: HandoffFacts): { label: string; value: string }[] {
  const rows: { label: string; value: string }[] = [];
  const add = (label: string, value: string | null | undefined) => {
    if (value) rows.push({ label: t(`messages:note.${label}`), value });
  };
  add("interest", facts.interest.join(", "));
  add("timeline", facts.timeline ? t(`messages:timeline.${facts.timeline}`) : null);
  add("role", facts.decision_role ? t(`messages:roles.${facts.decision_role}`) : null);
  add("budget", facts.budget_hint);
  add("company", facts.company);
  add("companySize", facts.company_size);
  add("region", facts.region);
  return rows;
}

/** Текст отказа действия: подкод CRM (`details.reason`), затем код BFF, затем общий. */
export function actionError(t: TFunction, error: unknown): string {
  if (!(error instanceof ApiError)) return t("messages:errors.generic");
  const reason = error.details["reason"];
  if (reason === "lead_taken") {
    const name = error.details["assigned_user_name"];
    return typeof name === "string" && name
      ? t("messages:errors.lead_taken", { name })
      : t("messages:errors.lead_taken_unknown");
  }
  if (reason === "not_lead_owner") {
    // LEAD-OWNER-1: отказ называет, кто ведёт лида и кто может это сделать
    const name = error.details["assigned_user_name"];
    const who = error.details["who_can"];
    const names = Array.isArray(who)
      ? who.flatMap((p: unknown) =>
          typeof p === "object" && p !== null && "name" in p && typeof p.name === "string"
            ? [p.name]
            : [],
        )
      : [];
    if (typeof name === "string" && name && names.length > 0) {
      return t("messages:errors.not_lead_owner_who", { name, names: names.join(", ") });
    }
    if (typeof name === "string" && name)
      return t("messages:errors.not_lead_owner_named", { name });
    if (names.length > 0)
      return t("messages:errors.not_lead_owner_who_only", { names: names.join(", ") });
  }
  if (typeof reason === "string") {
    const key = `messages:errors.${reason}`;
    const text = t(key, { defaultValue: "" });
    if (text) return text;
  }
  const known = codeText(t, error);
  if (known) return known;
  // Поле формы, на которое указал отказ (`details.fields`): «Выберите другой лид», «Укажите имя».
  const fields = error.details["fields"];
  const field = Array.isArray(fields) && typeof fields[0] === "string" ? fields[0] : null;
  const byField = field ? t(`messages:errors.field_${field}`, { defaultValue: "" }) : "";
  if (byField) return byField;
  const byCode = t(`messages:errors.${error.code}`, { defaultValue: "" });
  return byCode || t("messages:errors.generic");
}

/** Итог неудачной отправки ответа: текст для сотрудника и можно ли «Повторить» с тем же ключом. */
export interface SendFailure {
  text: string;
  retry: boolean;
  /** Итог отправки неизвестен: правка текста создаст новое сообщение (новый ключ) */
  unknown?: boolean;
}

/**
 * Канал отказал (502 `INTEGRATION_FAILED`, `delivery_failed`) — «Не отправлено: …» по каналу ответа `via` (Telegram, кабинет,
 * письмо), «Повторить» — кроме письма; CRM не ответила
 * (`BACKEND_UNAVAILABLE`, сеть) — «CRM не отвечает»; ответ ещё отправляется (409 `reply_in_progress`) — «ещё отправляется».
 * Во всех трёх «Повторить» безопасно: ключ повтора тот же, CRM не продублирует сообщение. Прочие отказы — без повтора.
 */
export function sendFailure(
  t: TFunction,
  error: unknown,
  via: string | null | undefined = "telegram",
): SendFailure {
  if (!(error instanceof ApiError))
    return { text: t("messages:errors.BACKEND_UNAVAILABLE"), retry: true };
  const reason = error.details["reason"];
  if (reason === "reply_in_progress")
    return { text: t("messages:errors.reply_in_progress"), retry: true };
  if (reason === "delivery_unknown")
    return { text: t("messages:errors.delivery_unknown"), retry: true, unknown: true };
  if (reason === "delivery_unconfirmed")
    return { text: t("messages:thread.delivery.unconfirmedFinal"), retry: false };
  if (error.code === "INTEGRATION_FAILED") {
    // Текст по каналу ответа (CH-1); «Повторить» — только там, где повтор тем же ключом что-то меняет.
    const key = via === "cabinet" ? "failedCabinet" : via === "email" ? "failedEmail" : "failed";
    return { text: t(`messages:composer.${key}`), retry: via !== "email" };
  }
  if (error.code === "BACKEND_UNAVAILABLE" || error.status >= 500)
    return { text: t("messages:errors.BACKEND_UNAVAILABLE"), retry: true };
  return { text: actionError(t, error), retry: false };
}

const LEAD_STATUS_OF_STAGE: Record<string, string> = {
  new: "new",
  engaged: "dialog",
  qualified: "dialog",
  handoff: "dialog",
  in_progress: "dialog",
  unresponsive: "no_answer",
  won: "client",
  customer: "client",
  lost: "lost",
};

// Источники и стадии сделки (DealStage контракта; open — старые записи); прочий код — нейтральное слово.
const NOTE_CODES = {
  source: new Set(["crm", "cabinet", "erp"]),
  deal: new Set([
    "request",
    "quoting",
    "quote_sent",
    "accepted",
    "contract",
    "invoiced",
    "paid",
    "fulfilment",
    "closing",
    "won",
    "lost",
    "open",
  ]),
};

/**
 * Текст заметки команды: у старых заметок CRM внутри остались коды («стадия «lost»», «источник: crm», «(won)»). Известные
 * коды показываются словами интерфейса; новые заметки CRM пишет уже словами, и они проходят без изменений.
 */
export function noteText(t: TFunction, text: string): string {
  const known = (group: "source" | "deal", code: string) =>
    t(`messages:noteWords.${group}.${NOTE_CODES[group].has(code) ? code : "other"}`);
  return text
    .replace(/прежний лид №(\d+) \(стадия «(\w+)»\)/, (whole, id: string, stage: string) => {
      const status = LEAD_STATUS_OF_STAGE[stage];
      return status
        ? `прежний лид L-${id.padStart(4, "0")} (стадия «${t(`dictionary:status.lead.${status}`)}»)`
        : whole;
    })
    .replace(/\(источник: (\w+)\)/, (_, code: string) => `(источник: ${known("source", code)})`)
    .replace(
      /(Стадия сделки в [^\s:]+: )(\w+) → (\w+)/,
      (_, head: string, from: string, to: string) =>
        `${head}${known("deal", from)} → ${known("deal", to)}`,
    )
    .replace(/ \((won|lost)\)(?=[ .])/, "");
}
