import type { TFunction } from "i18next";

import { ApiError } from "./errors";

/**
 * Lock text with the time to wait, the same on every screen that can answer 423 `ACCOUNT_LOCKED`. `null`: not a lock,
 * or the answer named no time (`Retry-After`), so the screen keeps its own text.
 */
export function lockedRetryText(t: TFunction, error: unknown): string | null {
  if (!(error instanceof ApiError) || error.code !== "ACCOUNT_LOCKED") return null;
  const seconds = Number(error.details["retry_after"]);
  if (!Number.isFinite(seconds) || seconds <= 0) return null;
  return t("common:accountLockedRetryIn", { minutes: Math.ceil(seconds / 60) });
}
