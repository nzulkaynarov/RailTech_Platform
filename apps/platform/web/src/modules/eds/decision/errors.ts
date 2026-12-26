import { statusReason } from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";
import { APPROVAL_KEYS, useInvalidatePrefixes } from "../refreshKeys";

/** Причина отказа решения словарным ключом (`<ns>:form.reasons.<ключ>`). */
export type DecisionReason =
  | "route_closed"
  | "checklist_not_green"
  | "not_your_step"
  | "eds_not_granted"
  | "forbidden"
  | "unavailable"
  | "documents_unavailable"
  | "documents_limit"
  | "validation"
  | "unknown";

const KNOWN: ReadonlySet<string> = new Set<DecisionReason>([
  "route_closed",
  "checklist_not_green",
  "not_your_step",
  "eds_not_granted",
]);

/** Отказ ERP по документам товаров в письме КП (`details.backend_code`, QUOTE-ITEM-DOCS): окно обновляется, решение не принято. */
export function documentsFailure(
  error: unknown,
): "documents_unavailable" | "documents_limit" | null {
  if (!(error instanceof ApiError)) return null;
  const code = error.details["backend_code"];
  if (code === "DOCUMENT_NOT_AVAILABLE" || code === "DOCUMENT_FILE_MISSING") {
    return "documents_unavailable";
  }
  return code === "DOCUMENTS_TOO_MANY" || code === "DOCUMENTS_TOO_LARGE" ? "documents_limit" : null;
}

/**
 * Подкод EDS (`details.reason`), иначе причина по статусу ответа; сеть оборвалась до ответа — «недоступно». Незнакомый
 * 409 — не «уже решено»: так говорит только подкод `route_closed`.
 */
export function decisionReason(error: unknown): DecisionReason {
  if (error instanceof ApiError) {
    const documents = documentsFailure(error);
    if (documents) return documents;
    const reason = error.details["reason"];
    if (typeof reason === "string" && KNOWN.has(reason)) return reason as DecisionReason;
  }
  const status = statusReason(error);
  return status === "conflict" || status === "not_found" ? "unknown" : status;
}

/** Коды красных блокирующих строк чек-листа из 409 `checklist_not_green` (`details.failed`). */
export function failedCodes(error: unknown): string[] {
  if (!(error instanceof ApiError)) return [];
  const failed = error.details["failed"];
  return Array.isArray(failed) ? failed.filter((c): c is string => typeof c === "string") : [];
}

/** Решение уже принято или шаг не ваш — только подкоды `route_closed` и `not_your_step`: введённое больше не нужно. */
export function isTerminal(error: unknown): boolean {
  const reason = decisionReason(error);
  return reason === "route_closed" || reason === "not_your_step";
}

/** После решения сбрасываются списки и карточки КП и служебок, реестр документов, очередь и счётчики (`APPROVAL_KEYS`). */
export function useRefreshApprovals(): () => Promise<void> {
  return useInvalidatePrefixes(APPROVAL_KEYS);
}
