import type { TFunction } from "i18next";

/** Bot decisions (CRM `sandbox.decision_of`): the dialog policy actions plus `system`. */
export const BOT_DECISIONS = [
  "answer",
  "fallback",
  "handoff",
  "deliver_document",
  "choose_document",
  "silent",
  "system",
] as const;

/**
 * Why the bot decided so (CRM `dialog_policy.decide`, `agent_unavailable`, the start-link refusal). The same codes
 * live in `apps/platform/bff/app/feeds/bot_reasons.py` and `apps/crm/backend/app/services/channel_texts.py`; their
 * tests compare them with these dictionaries.
 */
export const BOT_REASONS = [
  "human_requested",
  "stop_word",
  "document_match",
  "document_lookup_erp",
  "document_not_found",
  "documents_ambiguous",
  "ack",
  "kb_unavailable",
  "customer_service",
  "smalltalk",
  "kb",
  "agent_unavailable",
  "low_score",
  "owner_mode",
  "not_the_clients_request",
] as const;

const known = (list: readonly string[], code: string) => list.includes(code);

/** Bot decision in words; an unknown code gets a neutral phrase, never the code itself. */
export function botDecisionLabel(t: TFunction, decision: string): string {
  return t(`dictionary:bot.decision.${known(BOT_DECISIONS, decision) ? decision : "other"}`);
}

/** `dialog: best_score=0.31 < 0.6` is `low_score`, `dialog: kb` is `kb`; a bare code stays as it is. */
function reasonCode(raw: string): string {
  const code = raw.replace(/^dialog:\s*/, "");
  if (code.startsWith("best_score=")) return "low_score";
  if (code.startsWith("owner_mode=")) return "owner_mode";
  return code;
}

export function botReasonLabel(t: TFunction, raw: string): string {
  const code = reasonCode(raw);
  return t(`dictionary:bot.reason.${known(BOT_REASONS, code) ? code : "other"}`);
}

/** Whether a journal value is a bot label (`dialog: …` notes and known codes); free text is left alone. */
export function isBotReason(raw: string): boolean {
  return raw.startsWith("dialog:") || known(BOT_REASONS, reasonCode(raw));
}
