import type { ImapConnector } from "../../../shared/api/generated/model";

/** Код сбоя сети, который не считается сбоем сразу (тот же, что у карточки службы «Почта» в состоянии системы). */
const TRANSIENT_KIND = "unavailable";
/** Сколько терпим сбои сети без удачного опроса (IMAP-RETRY: порог CRM `imap_warn_after_minutes` по умолчанию). */
export const IMAP_WARN_AFTER_MS = 15 * 60 * 1000;

/**
 * Состояние приёма почты для «Состояния» карточки: `failing` — сбой, о котором надо сказать; сбой сети, пока с последнего
 * удачного опроса прошло не больше 15 минут, — ещё `ok` (в строке опроса остаётся время удачного опроса).
 */
export function imapHealth(
  imap: Pick<ImapConnector, "configured" | "last_ok_at" | "last_error_kind">,
  now: number = Date.now(),
): "off" | "ok" | "failing" {
  if (!imap.configured) return "off";
  if (!imap.last_error_kind) return "ok";
  if (imap.last_error_kind === TRANSIENT_KIND && imap.last_ok_at) {
    return now - Date.parse(imap.last_ok_at) <= IMAP_WARN_AFTER_MS ? "ok" : "failing";
  }
  return "failing";
}
