import { ApiError } from "../../../shared/api/errors";

const KNOWN = ["inn", "legal_address", "bank_account"] as const;
export type Requisite = (typeof KNOWN)[number];

/** Недостающие реквизиты из отказа «Выставить счёт» (`details.missing`, LIST 8); чужие значения отбрасываются. */
export function missingRequisites(error: unknown): Requisite[] {
  if (!(error instanceof ApiError)) return [];
  const raw = error.details["missing"];
  if (!Array.isArray(raw)) return [];
  return KNOWN.filter((code) => raw.includes(code));
}

/** Отказ ERP выставить счёт из-за реквизитов своей компании: `reason` BFF у «Счетов» и у «Проектов» пишется по-разному. */
export function isRequisitesRefusal(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  const reason = error.details["reason"];
  return reason === "bank_details_required" || reason === "seller_bank_details_required";
}
