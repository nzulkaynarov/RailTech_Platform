import { describe, expect, it } from "vitest";

import i18n from "../i18n";
import { keepUnits } from "./units";

describe("keepUnits", () => {
  it("glues a number to its unit in ru, uz and en", () => {
    expect(keepUnits("повторите через 14 мин.")).toBe("повторите через 14\u00a0мин.");
    expect(keepUnits("14 daq. dan keyin, 2 MB")).toBe("14\u00a0daq. dan keyin, 2\u00a0MB");
    expect(keepUnits("in 3 days")).toBe("in 3\u00a0days");
  });

  it("leaves ordinary words after a number alone", () => {
    for (const text of ["5 с клиентом", "2 часовых пояса", "10 документов", "3 declined"]) {
      expect(keepUnits(text)).toBe(text);
    }
  });

  it("is applied to every interface string", () => {
    expect(i18n.t("common:accountLockedRetryIn", { minutes: 14 })).toContain("14\u00a0мин.");
  });
});
