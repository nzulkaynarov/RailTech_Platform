import { renderHook } from "@testing-library/react";
import { I18nextProvider } from "react-i18next";
import { describe, expect, it } from "vitest";

import { ApiError } from "../../../shared/api/errors";
import i18n from "../../../shared/i18n";
import { useErrorText } from "./api";

function text(details: Record<string, unknown>): string {
  void i18n.changeLanguage("ru");
  const { result } = renderHook(() => useErrorText(), {
    wrapper: ({ children }) => <I18nextProvider i18n={i18n}>{children}</I18nextProvider>,
  });
  return result.current(new ApiError(403, "FORBIDDEN", "x", "erp", details));
}

describe("RESP-CALC: отказ расчёта называет, кто может", () => {
  it("who_can есть — имена вместо «Недостаточно прав»", () => {
    expect(
      text({ reason: "zone_not_permitted", who_can: [{ name: "Пётр Закупкин", position: null }] }),
    ).toBe("Это делает: Пётр Закупкин.");
  });
  it("who_can пуст — честно: сейчас никто", () => {
    expect(text({ reason: "zone_not_permitted", who_can: [] })).toMatch(/не может никто/);
  });
  it("поля нет — прежний текст", () => {
    expect(text({ reason: "zone_not_permitted" })).toBe("Недостаточно прав.");
  });
});
