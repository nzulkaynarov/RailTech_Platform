import { describe, expect, it } from "vitest";

import { ApiError } from "../../../shared/api/errors";
import { decisionReason, isTerminal } from "./errors";

const refusal = (status: number, reason?: string) =>
  new ApiError(status, "CONFLICT", "x", "bff", reason === undefined ? {} : { reason });

describe("«Уже решено» — закрытый список подкодов", () => {
  it.each(["no_signing_authority", "something_new", undefined])(
    "незнакомый 409 (%s) не конец решения",
    (reason) => {
      expect(isTerminal(refusal(409, reason))).toBe(false);
      expect(decisionReason(refusal(409, reason))).toBe("unknown");
    },
  );

  it.each([
    [409, "route_closed"],
    [403, "not_your_step"],
  ])("%i %s — решение больше не принимается", (status, reason) => {
    expect(isTerminal(refusal(status, reason))).toBe(true);
  });
});
