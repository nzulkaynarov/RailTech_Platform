import { renderHook } from "@testing-library/react";
import { I18nextProvider } from "react-i18next";
import { describe, expect, it } from "vitest";

import { useReasonOf } from "../../../shared/api/actionError";
import { ApiError, type RefusalPerson } from "../../../shared/api/errors";
import i18n from "../../../shared/i18n";

function text(details: Record<string, unknown>, whoCan: RefusalPerson[] | null = null): string {
  void i18n.changeLanguage("ru");
  const { result } = renderHook(() => useReasonOf("calc"), {
    wrapper: ({ children }) => <I18nextProvider i18n={i18n}>{children}</I18nextProvider>,
  });
  const error = new ApiError(403, "FORBIDDEN", "x", "erp", details);
  error.whoCan = whoCan;
  return result.current(error);
}

describe("WAY-OUT: отказ расчёта — причина и «кто может» одним переводчиком", () => {
  it("who_can есть — причина и имена с должностью", () => {
    expect(
      text({ reason: "zone_not_permitted" }, [{ name: "Пётр Закупкин", position: "Снабженец" }]),
    ).toBe("Недостаточно прав. Это могут: Пётр Закупкин (Снабженец).");
  });
  it("who_can пуст — честно: сейчас никто", () => {
    expect(text({ reason: "zone_not_permitted" }, [])).toMatch(/Недостаточно прав\. .*никто/i);
  });
  it("поля нет — только причина", () => {
    expect(text({ reason: "zone_not_permitted" })).toBe("Недостаточно прав.");
  });
});
