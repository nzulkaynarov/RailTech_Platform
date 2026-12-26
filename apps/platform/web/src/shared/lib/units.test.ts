import { describe, expect, it } from "vitest";

import i18n from "../i18n";

// A number and its unit never break apart at a line end: the non-breaking space is part of OUR dictionary string,
// so an interpolated value (a client's text, a document name) is never rewritten.
describe("number and unit", () => {
  it("stay together in the account lock text of every language", () => {
    const lock = (language: string) =>
      i18n.getFixedT(language)("common:accountLockedRetryIn", { minutes: 14 });
    expect(lock("ru")).toContain("14\u00a0мин.");
    expect(lock("uz")).toContain("14\u00a0daqiqadan");
    expect(lock("en")).toMatch(/14\u00a0min/);
  });

  it("leave an interpolated value as it is", () => {
    expect(i18n.getFixedT("ru")("ui:fileSize.kb", { value: "200 шт." })).toBe("200 шт.\u00a0КБ");
  });
});
