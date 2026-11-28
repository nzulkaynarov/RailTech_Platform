import type { TFunction } from "i18next";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { useNotify } from "../notify/NotifyProvider";
import { ApiError } from "./errors";

/** Что подставить в текст причины: числа из `details` ответа (свободно, предел). */
function numbers(details: Record<string, unknown>): { free: number; max: number } {
  const free = details["free"];
  const max = details["max"];
  return { free: typeof free === "number" ? free : 0, max: typeof max === "number" ? max : 0 };
}

/**
 * Причина отказа действия словами — одно место для проектов и снабжения (СНАБ-1, ПОДПИСЬ-1). Порядок поиска текста:
 * подкод ERP/EDS (`details.reason`) в словаре модуля `ns` (`errors.<код>`), затем в общем (`common:actionError.<код>`);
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
  const reason = error.details["reason"];
  const byReason = typeof reason === "string" ? pick(reason) : null;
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
  return t(key, numbers(error.details));
}

/** Причина отказа словами для модуля `ns`: `const reason = useReasonText("stock"); … reason(error)`. */
export function useReasonText(ns: string, conflict?: string): (error: unknown) => string {
  const { t } = useTranslation(["common", ns]);
  return useCallback((error: unknown) => actionReason(t, error, ns, conflict), [t, ns, conflict]);
}

/**
 * Отказ действия без своего места на экране — сообщением «Не удалось …: причина». Отдаётся в `onError` мутации и в
 * `.catch` обещания; отказ 403 называет причину, а не молчит.
 */
export function useActionError(
  ns: string,
  failed?: string,
  conflict?: string,
): (error: unknown) => void {
  const { t } = useTranslation(["common", ns]);
  const notify = useNotify();
  return useCallback(
    (error: unknown) => {
      const reason = actionReason(t, error, ns, conflict);
      notify.error(failed ? `${failed}: ${reason}` : t("common:actionError.failed", { reason }));
    },
    [t, notify, ns, failed, conflict],
  );
}
