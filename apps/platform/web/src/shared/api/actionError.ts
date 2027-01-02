import { useQueryClient } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { useNotify } from "../notify/NotifyProvider";
import {
  holdersSentence,
  whoSentence,
  holderNames,
  unnamedOrNobody,
} from "../../features/capabilities/holders";
import {
  getGetCapabilityHoldersQueryOptions,
  getGetMyCapabilitiesQueryOptions,
} from "./generated/platform-bff";
import { ApiError, type RefusalPerson } from "./errors";
import { formatDate } from "../lib/dates";

/** Как модуль говорит об отказах: подкод общего 409 и называть ли тех, кто выдаёт возможность, при 403. */
export interface ActionErrorOptions {
  /** Подкод модуля «уже в другом статусе» для общего 409 */
  conflict?: string;
  /** 403 говорит «у вас нет такой возможности. Это могут: …» (ACCESS-HINT: держатели раздела из `details` отказа; нет их —
   *  те, кто выдаёт возможность; кэш «Мои возможности» или один запрос) */
  grantors?: boolean;
}

/**
 * Кто может — фраза «Это могут: Имя (должность), …» из `who_can` отказа (WAY-OUT); `null` — сервер никого не назвал.
 * Единственное место, где отказ превращается в «кто может»: экраны и сообщения берут её отсюда.
 */
export function whoCanSentence(t: TFunction, error: unknown): string | null {
  return error instanceof ApiError ? whoCanOf(t, error.whoCan, error.unnamedHolders) : null;
}

/**
 * «Это могут: …» из списка людей, который назвал сервер; пустой — администратор Платформы, если он есть (`unnamed`),
 * иначе «не может никто»; `null` — сервер не назвал.
 */
export function whoCanOf(
  t: TFunction,
  people: readonly RefusalPerson[] | null | undefined,
  unnamed?: boolean,
): string | null {
  if (people === null || people === undefined) return null;
  if (people.length === 0) return unnamedOrNobody(t, unnamed);
  return whoSentence(t, people);
}

/**
 * Что подставить в текст причины из `details` ответа: числа (свободно, предел), имя того, кто уже ведёт (`executor`), и кто
 * уже сделал это (`by`; `side` — сторона, выбирает вариант фразы `<код>_you` / `<код>_staff` / `<код>_client`) и когда
 * (`at` — датой и временем компании).
 */
function values(details: Record<string, unknown>): {
  free: number;
  max: number;
  seconds: number;
  name: string;
  by?: string;
  context?: string;
  at?: string;
} {
  const free = details["free"];
  const max = details["max"];
  const seconds = details["retry_after"];
  const name = details["executor"];
  const by = details["by"];
  const side = details["side"];
  const at = details["at"];
  return {
    free: typeof free === "number" ? free : 0,
    max: typeof max === "number" ? max : 0,
    seconds: typeof seconds === "number" ? seconds : 60,
    name: typeof name === "string" ? name : "",
    ...(typeof by === "string" && typeof side === "string" && typeof at === "string"
      ? { by, context: side, at: formatDate(at, { style: "datetime" }) }
      : {}),
  };
}

/** Общие тексты по статусу ответа: кодом отказа они не считаются. */
const GENERIC_KEYS = new Set([
  "failed",
  "unknown",
  "unavailable",
  "payload",
  "forbidden",
  "conflict",
  "forbiddenPart",
]);

/** Коды ответа BFF, выведенные из статуса: внутри них подкод уточняет причину. Остальные коды названы сами. */
const STATUS_CODES = new Set([
  "BACKEND_UNAVAILABLE",
  "BAD_REQUEST",
  "CONFLICT",
  "FORBIDDEN",
  "INTERNAL_ERROR",
  "METHOD_NOT_ALLOWED",
  "NOT_FOUND",
  "PAYLOAD_TOO_LARGE",
  "REQUEST_TIMEOUT",
  "SESSION_EXPIRED",
  "TOO_MANY_REQUESTS",
  "UNSUPPORTED_MEDIA_TYPE",
  "VALIDATION_ERROR",
  "VALIDATION_FAILED",
]);

/** Отказ назван самим кодом ответа (`EMAIL_EXISTS`, `LAST_ADMIN`): он решает первым, подкод его не подменяет. */
function isNamed(error: ApiError): boolean {
  return !STATUS_CODES.has(error.code) && !error.code.startsWith("HTTP_");
}

/**
 * Коды отказа от точного к общему: подкод `details.reason`, затем код бэкенда `details.backend_code` — 403, 404 и 409
 * доезжают от ERP только им (WAY-OUT).
 */
function codesOf(error: ApiError): string[] {
  const reason = error.details["reason"];
  const backend = error.details["backend_code"];
  const codes = [
    typeof reason === "string" ? reason : "",
    typeof backend === "string" ? (backend.split(":")[0] ?? "").toLowerCase() : "",
  ];
  return codes.filter((code) => code !== "" && !GENERIC_KEYS.has(code));
}

/**
 * Причина и «кто может»: названные люди идут сразу за причиной; не назван никто — за ней идёт, где это выдают
 * (`common:actionWhere.<код>`), чтобы имена не читались как «кто ведёт эту страницу».
 */
function withWho(t: TFunction, key: string, text: string, who: string | null): string {
  if (who !== null) return `${text} ${who}`;
  const where = key.startsWith(COMMON)
    ? t(`common:actionWhere.${key.slice(COMMON.length)}`, { defaultValue: "" })
    : "";
  return where === "" ? text : `${text} ${where}`;
}

const COMMON = "common:actionError.";

/**
 * Текст отказа по коду из общего словаря `common:actionError.<код>` с «кто может», если сервер назвал; `null` — текста нет.
 * Модули со своим разбором зовут его перед своим общим текстом, чтобы один код говорил одно и то же на всех экранах.
 */
export function codeText(t: TFunction, error: unknown): string | null {
  if (!(error instanceof ApiError) || isNamed(error)) return null;
  for (const code of codesOf(error)) {
    const key = `common:actionError.${code}`;
    if (t(key, { defaultValue: "" }) === "") continue;
    return withWho(t, key, t(key, values(error.details)), whoCanSentence(t, error));
  }
  return null;
}

/**
 * Причина отказа действия словами — одно место для проектов и снабжения (СНАБ-1, ПОДПИСЬ-1). Порядок поиска текста:
 * подкод ERP/EDS (`details.reason`, затем `details.backend_code`) в словаре модуля `ns` (`errors.<код>`), затем в общем (`common:actionError.<код>`);
 * иначе — по статусу ответа (403, 409, 413, недоступно), иначе «Не получилось». `conflict` — подкод модуля, который
 * говорит «уже в другом статусе» для общего 409.
 */
export function actionReason(t: TFunction, error: unknown, ns: string, conflict?: string): string {
  const find = (...keys: string[]): string | null => {
    for (const key of keys) {
      if (t(key, { defaultValue: "" }) !== "") return key;
    }
    return null;
  };
  const pick = (code: string): string | null =>
    find(`${ns}:errors.${code}`, `common:actionError.${code}`);
  if (!(error instanceof ApiError)) {
    return t(
      pick(error instanceof TypeError ? "unavailable" : "unknown") ?? "common:actionError.unknown",
    );
  }
  // названный код ответа решает первым; его подкод уточняет только словарём самого модуля, не общим
  const named = isNamed(error);
  const byReason =
    (named ? pick(error.code) : null) ??
    codesOf(error)
      .map((code) => (named ? find(`${ns}:errors.${code}`) : pick(code)))
      .find((key) => key !== null) ??
    null;
  const byStatus =
    error.status === 413
      ? pick("payload")
      : error.status === 403
        ? pick("forbidden")
        : error.status === 409
          ? ((conflict ? pick(conflict) : null) ?? pick("conflict"))
          : error.status >= 500 || error.status === 0
            ? pick("unavailable")
            : null;
  const key = byReason ?? byStatus ?? pick("unknown") ?? "common:actionError.unknown";
  return withWho(t, key, t(key, values(error.details)), whoCanSentence(t, error));
}

/** Причина отказа словами для модуля `ns`: `const reason = useReasonOf("stock"); … reason(error)`. */
export function useReasonOf(ns: string, conflict?: string): (error: unknown) => string {
  const { t } = useTranslation(["common", ns]);
  return useCallback((error: unknown) => actionReason(t, error, ns, conflict), [t, ns, conflict]);
}

/**
 * Причина отказа словами, когда ответ можно подождать: у 403 с `grantors` к причине добавляются имена тех, кто выдаёт
 * возможность (ПОДПИСЬ-1); `inSentence` — причина встаёт после «Не получилось: » (с маленькой буквы), иначе это
 * законченная фраза.
 */
export function useDescribeAction(
  ns: string,
  options: ActionErrorOptions = {},
): (error: unknown, inSentence: boolean) => Promise<string> {
  const { t } = useTranslation(["common", ns]);
  const { t: tc } = useTranslation("capabilities");
  const client = useQueryClient();
  const { conflict, grantors = false } = options;
  const reason = useCallback(
    async (error: unknown, inSentence: boolean): Promise<string> => {
      if (!grantors || !(error instanceof ApiError) || error.status !== 403) {
        return actionReason(t, error, ns, conflict);
      }
      // the refusal's own reason goes first, then who can; the generic "no access" only when the code has no text
      const own = codesOf(error)
        .flatMap((code) => [`${ns}:errors.${code}`, `common:actionError.${code}`])
        .find((candidate) => t(candidate, { defaultValue: "" }) !== "");
      const generic = inSentence ? "forbiddenPart" : "forbidden";
      const key =
        own ??
        [`${ns}:errors.${generic}`, `common:actionError.${generic}`].find(
          (candidate) => t(candidate, { defaultValue: "" }) !== "",
        );
      const first = key ? t(key, values(error.details)) : t("common:actionError.unknown");
      const head = inSentence && !own ? `${first}.` : first;
      const named = whoCanSentence(t, error);
      if (named !== null) return `${head} ${named}`;
      // nobody is named: where the right is given, when the code says it
      const unnamed = own ? withWho(t, own, head, null) : head;
      const resource = error.details["resource"];
      if (typeof resource === "string") {
        const need = error.details["need"] === "read" ? "read" : "full";
        const who = await client
          .query({
            ...getGetCapabilityHoldersQueryOptions({ resource, need }),
            staleTime: 60_000,
          })
          .then((holders) => holdersSentence(tc, holders))
          .catch(() => null);
        if (who !== null) return `${head} ${who}`;
      }
      const names = await client
        .query({ ...getGetMyCapabilitiesQueryOptions(), staleTime: 60_000 })
        .then((mine) => holderNames(tc, mine.grantors ?? []))
        .catch(() => "");
      if (names === "") return unnamed;
      return `${head} ${tc(own ? "denied.actionGrantors" : "denied.cantGrantors", { names })}`;
    },
    [t, tc, client, ns, conflict, grantors],
  );
  return useCallback(
    async (error: unknown, inSentence: boolean) => {
      const text = await reason(error, inSentence);
      return inSentence ? afterColon(text) : text;
    },
    [reason],
  );
}

/** Names that keep their capital in the middle of a sentence. */
const PROPER_START = /^(?:Telegram|Didox|Кабинет|Платформ)/;

/**
 * A reason that goes after «Не получилось: » starts with a small letter; an abbreviation («КП», «PDF») and a name
 * stay as they are.
 */
function afterColon(text: string): string {
  const [first = "", second = ""] = text;
  if (PROPER_START.test(text) || second !== second.toLowerCase()) return text;
  return first.toLowerCase() + text.slice(1);
}

/**
 * Отказ действия без своего места на экране — сообщением «Не удалось …: причина». Отдаётся в `onError` мутации и в
 * `.catch` обещания; отказ 403 называет причину, а не молчит.
 */
export function useActionError(
  ns: string,
  failed?: string,
  options: ActionErrorOptions = {},
): (error: unknown) => void {
  const { t } = useTranslation(["common", ns]);
  const notify = useNotify();
  const describe = useDescribeAction(ns, options);
  return useCallback(
    (error: unknown) => {
      // the action went through: «did not work: …» would invite repeating it
      if (error instanceof ApiError && error.details["reason"] === "done_not_reread") {
        notify.error(t("common:actionError.done_not_reread"));
        return;
      }
      void describe(error, true).then((reason) => {
        notify.error(failed ? `${failed}: ${reason}` : t("common:actionError.failed", { reason }));
      });
    },
    [t, notify, failed, describe],
  );
}

export type StatusReason =
  "forbidden" | "not_found" | "conflict" | "validation" | "unavailable" | "unknown";

/**
 * Причина отказа по статусу ответа — одна лестница на всех (WAY-OUT): модули разбирают только свои подкоды
 * `details.reason`, а 403/404/409/422/недоступно решает она. Сеть оборвалась до ответа — «недоступно».
 */
export function statusReason(error: unknown): StatusReason {
  if (error instanceof ApiError) {
    if (error.status === 403) return "forbidden";
    if (error.status === 404) return "not_found";
    if (error.status === 409) return "conflict";
    if (error.status === 422) return "validation";
    if (error.status >= 500 || error.status === 0) return "unavailable";
    return "unknown";
  }
  return error instanceof TypeError ? "unavailable" : "unknown";
}
