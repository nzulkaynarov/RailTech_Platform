import type { TFunction } from "i18next";

import { codeText } from "../../../shared/api/actionError";
import { ApiError } from "../../../shared/api/errors";

/** Причины (`details.reason`) контракта BFF 0.8.0, у которых есть свой текст (`company:errors.reason.*`). */
const REASONS = new Set([
  "lookup_in_use",
  "category_has_children",
  "template_in_use",
  "template_missing_required_blocks",
  "doc_prefix_taken",
  "already_reviewed",
  "invalid_numbering_pattern",
  "invalid_registry_numbering",
  "file_too_large",
  "multipart_required",
  "unsupported_type",
  "field_not_in_reference",
  "reason_required",
  "category_required",
  "fx_rate_invalid",
  "fx_rate_date_invalid",
  "fx_rate_date_in_future",
  "fx_rate_date_too_old",
  "email_template_protected",
]);

/**
 * Текст ошибки Admin · Компания по коду контракта (`COMPANY_NOT_SET`, `VALIDATION_FAILED`, `CONFLICT`, `FORBIDDEN`,
 * `BACKEND_UNAVAILABLE`): причина (`details.reason`) важнее кода; отказ ERP (`source = erp`) — отдельный текст: право на
 * операцию решает ERP, а не раздел Платформы.
 */
export function companyErrorText(t: TFunction, error: unknown): string {
  const base = "company:errors.";
  if (!(error instanceof ApiError)) return t(`${base}DEFAULT`);
  const reason = error.details["reason"];
  if (typeof reason === "string" && REASONS.has(reason)) return t(`${base}reason.${reason}`);
  const known = codeText(t, error);
  if (known) return known;
  if (error.code === "FORBIDDEN") {
    if (error.details["restricted"] === "cost_margin") return t(`${base}MARGIN_FORBIDDEN`);
    return t(error.source === "erp" ? `${base}ERP_FORBIDDEN` : `${base}FORBIDDEN`);
  }
  if (
    ["COMPANY_NOT_SET", "VALIDATION_FAILED", "CONFLICT", "BACKEND_UNAVAILABLE"].includes(error.code)
  ) {
    return t(`${base}${error.code}`);
  }
  return t(`${base}DEFAULT`);
}

/** Обязательные блоки договора, счёта или акта, которых нет в тексте шаблона (`details.missing_blocks`, C2A-G-5). */
export function missingBlocks(error: unknown): { code: string; label: string }[] {
  if (!(error instanceof ApiError)) return [];
  const blocks = error.details["missing_blocks"];
  if (!Array.isArray(blocks)) return [];
  return blocks.flatMap((b: unknown) => {
    if (typeof b !== "object" || b === null) return [];
    const { code, label } = b as Record<string, unknown>;
    return typeof code === "string" && typeof label === "string" ? [{ code, label }] : [];
  });
}

/** Поля формы, которые ERP назвала в 422 (`details.fields`). */
export function errorFields(error: unknown): string[] {
  if (!(error instanceof ApiError)) return [];
  const fields = error.details["fields"];
  return Array.isArray(fields) ? fields.filter((f): f is string => typeof f === "string") : [];
}

/** A reason of the refusal that has its own words (`details.reason`). */
export function errorReason(error: unknown): string | null {
  const reason = error instanceof ApiError ? error.details["reason"] : null;
  return typeof reason === "string" && REASONS.has(reason) ? reason : null;
}

/** A refusal whose named fields are not on the form is said above it, never dropped. */
export function unplacedError(error: unknown, form: object): unknown {
  if (!error || errorFields(error).some((name) => name in form)) return undefined;
  return error;
}

/** Ключ текста для поля нумерации, названного в 422: маска, обозначение обращения или занятый префикс. */
export function numberingErrorKey(field: string, error: unknown): string {
  if (field === "pattern") return "numbering.maskInvalid";
  if (error instanceof ApiError && error.details["reason"] === "ticket_label_invalid") {
    return "numbering.ticketLabelInvalid";
  }
  return "numbering.prefixTaken";
}

/** Причины по полям из 422 ERP (`details.field_reasons`, ADR-0029): `{поле: код}`. */
export function fieldReasons(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError)) return {};
  const raw = error.details["field_reasons"];
  if (typeof raw !== "object" || raw === null) return {};
  return Object.fromEntries(
    Object.entries(raw as Record<string, unknown>).filter(
      (entry): entry is [string, string] => typeof entry[1] === "string",
    ),
  );
}

export const isCompanyNotSet = (error: unknown) =>
  error instanceof ApiError && error.code === "COMPANY_NOT_SET";
