import { HttpResponse } from "msw";

/** Password and second factor code on which the mocks answer «locked» (423 with `Retry-After`). */
export const DEMO_LOCKED_PASSWORD = "locked-password";
export const DEMO_LOCKED_CODE = "999999";

export function lockedAnswer(retryAfter: string | null = "840") {
  return HttpResponse.json(
    { code: "ACCOUNT_LOCKED", message: "locked", source: "crm" },
    { status: 423, headers: retryAfter === null ? {} : { "Retry-After": retryAfter } },
  );
}
