import { ApiError } from "./errors";

/** Подкоды 409: документ уже не тот, что был на экране, когда открывали окно. */
const CHANGED: ReadonlySet<string> = new Set([
  "document_changed",
  "send_window_stale",
  "send_not_available",
  "already_issued",
  "cancelled",
  "contract_transition_not_allowed",
  "invalid_status",
  "route_closed",
]);

/** Отказ значит «документ исчез или изменил состояние под открытым окном» (OUT-B-2), а не «повторите». */
export function isDocumentChanged(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  if (error.status === 404) return true;
  const reason = error.details["reason"];
  return error.status === 409 && typeof reason === "string" && CHANGED.has(reason);
}
