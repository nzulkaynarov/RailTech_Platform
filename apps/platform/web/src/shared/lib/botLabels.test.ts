import { describe, expect, it } from "vitest";

import i18n from "../i18n";
import { BOT_DECISIONS, BOT_REASONS, botDecisionLabel, botReasonLabel } from "./botLabels";

type T = Parameters<typeof botReasonLabel>[0];
const fixed = (lng: string) => i18n.getFixedT(lng, "dictionary") as unknown as T;

describe("bot labels in words", () => {
  for (const lng of ["ru", "uz", "en"]) {
    it(`${lng}: every decision and reason code has its own text`, () => {
      const t = fixed(lng);
      for (const code of [...BOT_DECISIONS, "other"]) {
        expect(i18n.exists(`dictionary:bot.decision.${code}`, { lng, fallbackLng: false })).toBe(
          true,
        );
      }
      for (const code of [...BOT_REASONS, "other"]) {
        expect(i18n.exists(`dictionary:bot.reason.${code}`, { lng, fallbackLng: false })).toBe(
          true,
        );
      }
      for (const code of BOT_REASONS) expect(botReasonLabel(t, code)).not.toBe(code);
    });
  }

  it("reads the CRM note and never shows an unknown code", () => {
    const t = fixed("ru");
    expect(botReasonLabel(t, "dialog: document_match")).toBe("найден нужный документ");
    expect(botReasonLabel(t, "dialog: best_score=0.31 < 0.6")).toBe(
      "в базе знаний нет уверенного ответа",
    );
    expect(botReasonLabel(t, "dialog: brand_new_code")).toBe("другая причина");
    expect(botDecisionLabel(t, "brand_new_decision")).toBe("другое решение бота");
  });
});
