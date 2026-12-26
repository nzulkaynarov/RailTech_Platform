import type { TFunction } from "i18next";

import { codeText } from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";

/**
 * Текст отказа словами: подкод CRM (`details.reason`), затем код ответа BFF, затем общий текст. `prefix` — ключ словаря
 * с ошибками экрана (`request:errors`).
 */
export function reasonError(t: TFunction, prefix: string, error: unknown): string {
  if (error instanceof ApiError) {
    const reason = error.details["reason"];
    if (typeof reason === "string") {
      const text = t(`${prefix}.${reason}`, { defaultValue: "" });
      if (text) return text;
    }
    const known = codeText(t, error);
    if (known) return known;
    const byCode = t(`${prefix}.${error.code}`, { defaultValue: "" });
    if (byCode) return byCode;
  }
  return t(`${prefix}.generic`);
}

/** Контакт компании, который сервер узнал в человеке заявки (409 `contact_matches_existing`); иначе `null`. */
export function matchedContactOf(
  error: unknown,
): { id: number; name: string; channel: string } | null {
  if (!(error instanceof ApiError) || error.details["reason"] !== "contact_matches_existing") {
    return null;
  }
  const { contact_id: id, contact_name: name, contact_channel: channel } = error.details;
  if (typeof id !== "number" || typeof name !== "string") return null;
  return { id, name, channel: typeof channel === "string" ? channel : "" };
}
