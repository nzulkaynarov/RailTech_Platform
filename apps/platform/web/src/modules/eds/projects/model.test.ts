import { describe, expect, it } from "vitest";

import { clientStatusKey } from "./model";

describe("clientStatusKey", () => {
  it("names our step while the move is ours, and ERP's status otherwise", () => {
    expect(clientStatusKey("contract_review", { our_turn: "answer_remarks" })).toBe(
      "answer_remarks",
    );
    expect(clientStatusKey("contract_signing", { our_turn: "new_edition" })).toBe("new_edition");
    expect(clientStatusKey("contract_review", { our_turn: null })).toBe("contract_review");
    expect(clientStatusKey("contract_review", null)).toBe("contract_review");
  });
});
