import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { I18nextProvider } from "react-i18next";
import { describe, expect, it } from "vitest";

import i18n from "../../../shared/i18n";
import { useLostReasonText } from "./lostReason";

const names = { ru: "Нет бюджета", uz: "Byudjet yöq", en: "No budget" };

function textIn(lang: string, reason: Parameters<ReturnType<typeof useLostReasonText>>[0]) {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <I18nextProvider i18n={i18n}>{children}</I18nextProvider>
  );
  void i18n.changeLanguage(lang);
  return renderHook(() => useLostReasonText()(reason), { wrapper }).result.current;
}

describe("useLostReasonText: подпись причины отказа по коду справочника", () => {
  it("запись с кодом — подпись на языке интерфейса", () => {
    const reason = { lost_reason: "Нет бюджета", lost_reason_names: names };
    expect(textIn("ru", reason)).toBe("Нет бюджета");
    expect(textIn("uz", reason)).toBe("Byudjet yöq");
    expect(textIn("en", reason)).toBe("No budget");
  });

  it("нет перевода на языке — русская подпись", () => {
    expect(textIn("en", { lost_reason_names: { ...names, en: "" } })).toBe("Нет бюджета");
  });

  it("прежняя запись без кода — текст как есть, на любом языке", () => {
    const old = { lost_reason: "Выбрал другого поставщика", lost_reason_names: null };
    expect(textIn("ru", old)).toBe("Выбрал другого поставщика");
    expect(textIn("uz", old)).toBe("Выбрал другого поставщика");
  });

  it("причины нет — пусто", () => {
    expect(textIn("ru", {})).toBeNull();
  });
});
