import { useQueryClient } from "@tanstack/react-query";
import type { TFunction } from "i18next";

import { codeText } from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";
import type {
  BusDelivery,
  BusDomain,
  BusInboxEntry,
  BusSourceState,
  BusSources,
} from "../../../shared/api/generated/model";

/** Домены журнала в порядке экрана (как в ответе BFF). */
export const DOMAINS: readonly BusDomain[] = ["crm", "erp", "eds"];

/** Ключ строки доставки: id уникален только внутри домена. */
export function deliveryKey(delivery: Pick<BusDelivery, "domain" | "id">): string {
  return `${delivery.domain}:${String(delivery.id)}`;
}

export function inboxKey(entry: Pick<BusInboxEntry, "domain" | "event_id">): string {
  return `${entry.domain}:${entry.event_id}`;
}

/** Тип события без общего префикса и версии: `uz.railtech.erp.quote.sent.v1` → `erp.quote.sent`. */
export function shortType(type: string): string {
  return type.replace(/^uz\.railtech\./, "").replace(/\.v\d+$/, "");
}

/** Имя подписчика для людей: известные сервисы ансамбля — словами, остальные — как в файле подписок. */
const KNOWN_SUBSCRIBERS = ["crm", "erp", "eds", "platform-bff"] as const;

export function subscriberName(t: TFunction, name: string): string {
  return (KNOWN_SUBSCRIBERS as readonly string[]).includes(name)
    ? t(`bus:subscriberNames.${name}`)
    : name;
}

export function domainName(t: TFunction, domain: BusDomain): string {
  return t(`bus:domains.${domain}`);
}

export type DeliveryWord = "pending" | "retrying" | "in_flight" | "delivered" | "dead";

/** Ждущая доставка после неудачной попытки — «Ждёт повтора», а не «Ждёт отправки». */
export function deliveryWord(delivery: BusDelivery): DeliveryWord {
  if (delivery.status === "pending" && delivery.attempts > 0) return "retrying";
  return delivery.status;
}

export type InboxWord = "received" | "retrying" | "processed" | "failed" | "skipped";

export function inboxWord(entry: BusInboxEntry): InboxWord {
  if (entry.status === "received" && entry.error) return "retrying";
  return entry.status;
}

/** Возраст «самого старого недоставленного» словами: секунды, минуты, часы, дни. */
export function ageText(t: TFunction, seconds: number | null): string | null {
  if (seconds === null) return null;
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return t("bus:age.seconds", { count: s });
  if (s < 3600) return t("bus:age.minutes", { count: Math.floor(s / 60) });
  if (s < 86400) return t("bus:age.hours", { count: Math.floor(s / 3600) });
  return t("bus:age.days", { count: Math.floor(s / 86400) });
}

/** Домены, о которых стоит сказать плашкой: не ответил, отказал; «нет доступа» — только если домен в фильтре. */
export function troubledSources(
  sources: BusSources | undefined,
): { domain: BusDomain; state: Exclude<BusSourceState, "ok"> }[] {
  if (!sources) return [];
  return DOMAINS.flatMap((domain) => {
    const state = sources[domain];
    return state === "unavailable" || state === "forbidden" ? [{ domain, state }] : [];
  });
}

/**
 * `sources` всех загруженных страниц: домен, который не ответил или отказал хотя бы на одной, остаётся таким —
 * плашка «данные неполные» не пропадает после «Показать ещё» (строк этого домена в списке нет).
 */
export function mergeSources(pages: readonly { sources: BusSources }[]): BusSources | undefined {
  const last = pages.at(-1);
  if (!last) return undefined;
  const merged = { ...last.sources };
  for (const page of pages) {
    for (const domain of DOMAINS) {
      const state = page.sources[domain];
      if (state === "unavailable" || state === "forbidden") merged[domain] = state;
    }
  }
  return merged;
}

/** Сброс кэша журнала после повтора: сводка, доставки и inbox перечитываются. */
export function useRefreshBus(): () => void {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({
      predicate: (query) => String(query.queryKey[0]).startsWith("/api/v1/admin/bus"),
    });
  };
}

const CODES = ["FORBIDDEN", "BACKEND_UNAVAILABLE", "VALIDATION_FAILED"] as const;

/** Ошибка действия журнала словами; источник (домен) — в тексте плашки над таблицей, здесь только суть. */
export function busErrorText(t: TFunction, error: unknown): string {
  const known = codeText(t, error);
  if (known) return known;
  if (error instanceof ApiError && (CODES as readonly string[]).includes(error.code)) {
    return t(`bus:errors.${error.code}`);
  }
  return t("bus:errors.DEFAULT");
}

/**
 * Column widths of the journal tables, one rule for all of them: the error column holds the longest phrase in two
 * lines, every other column but one is as wide as its content, and that one takes the rest. So the tables fit the
 * frame beside the open settings menu (about 1100 px at 1440).
 */
export const BUS_COLUMN = {
  time: 150,
  domain: 80,
  peer: 120,
  status: 140,
  attempts: 100,
  subscriber: 170,
  queue: 90,
  dead: 130,
  oldest: 110,
  error: 260,
} as const;

export type HandlerFailure =
  "server" | "denied" | "rejected" | "unreachable" | "deferred" | "unhandled" | "other";

/** A failed attempt is named by its exception class (`rt_bus`: `"ConnectError: …"`), matched at the start only. */
const UNREACHABLE =
  /^(?:DeadlineExceeded|TimeoutError|TimeoutException|ConnectTimeout|ReadTimeout|WriteTimeout|PoolTimeout|ConnectError|ReadError|WriteError|CloseError|NetworkError|RemoteProtocolError|ProxyError|ConnectionError|ConnectionRefusedError|ConnectionResetError|InvalidURL|UnsupportedProtocol|OSError)\b/;

/**
 * What the raw `last_error` / `error` of the journal stands for. The strings are the ones `rt_bus` writes:
 * an HTTP answer, an exception of the attempt or of the handler, a postponement or a skip with its reason.
 */
export function handlerFailure(raw: string): HandlerFailure {
  const last = raw.replace(/^retries exhausted after \d+ attempts?; last: /, "");
  const status = /^HTTP (\d{3})\b/.exec(last)?.[1];
  if (status) {
    if (status === "401" || status === "403") return "denied";
    return status.startsWith("5") ? "server" : "rejected";
  }
  if (/^subscriber '[^']*' (?:is disabled|not in subscriptions)|^no secret /.test(last)) {
    return "deferred";
  }
  if (/^(?:no handler for|unknown type) /.test(last)) return "unhandled";
  if (/^(?:invalid data:|ValidationError\b)/.test(last)) return "rejected";
  return UNREACHABLE.test(last) ? "unreachable" : "other";
}

export function handlerErrorText(t: TFunction, raw: string): string {
  return t(`bus:handlerError.${handlerFailure(raw)}`);
}
