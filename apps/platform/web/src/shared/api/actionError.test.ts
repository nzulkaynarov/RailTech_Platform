import { describe, expect, it } from "vitest";

import i18n from "../i18n";
import { ApiError } from "./errors";
import { actionReason } from "./actionError";

const error = (status: number, details: Record<string, unknown> = {}) =>
  new ApiError(status, "X", "x", "erp", details);

// СНАБ-1: один разбор причин отказа для проектов и снабжения — подкод модуля, затем общий словарь, затем статус
describe("причина отказа действия словами", () => {
  for (const lng of ["ru", "uz", "en"]) {
    const t = i18n.getFixedT(lng, "stock") as unknown as Parameters<typeof actionReason>[0];
    it(`${lng}: подкод модуля, общий подкод, статус и «не получилось» дают разные непустые тексты`, () => {
      const module = actionReason(t, error(404, { reason: "supplier_not_found" }), "stock");
      const common = actionReason(t, error(403), "ui");
      const status = actionReason(t, error(409), "ui");
      const unknown = actionReason(t, error(418), "stock");
      const set = new Set([module, common, status, unknown]);
      expect(set.size).toBe(4);
      for (const text of set) expect(text.trim()).not.toBe("");
    });
  }

  it("ru: 403 с подкодом называет причину, а не «не удалось» без неё", () => {
    const t = i18n.getFixedT("ru", "stock") as unknown as Parameters<typeof actionReason>[0];
    expect(actionReason(t, error(403, { reason: "role_not_permitted" }), "stock")).toBe(
      "Это действие не положено вашей роли.",
    );
    // модуль без своих слов — общий словарь
    expect(actionReason(t, error(403), "ui")).toBe("У вас нет такой возможности.");
  });

  it("ru: общий 409 — свой подкод модуля; сеть и 5xx — «не загрузилось»", () => {
    const t = i18n.getFixedT("ru", "stock") as unknown as Parameters<typeof actionReason>[0];
    expect(actionReason(t, error(409), "stock", "conflict")).toBe(
      "Заказ уже в другом статусе: обновите экран.",
    );
    expect(actionReason(t, error(502), "stock")).toBe("Данные не загрузились. Повторите позже.");
    expect(actionReason(t, new TypeError("net"), "stock")).toBe(
      "Данные не загрузились. Повторите позже.",
    );
  });

  it("ru: числа из ответа подставляются в текст", () => {
    const t = i18n.getFixedT("ru", "stock") as unknown as Parameters<typeof actionReason>[0];
    expect(actionReason(t, error(409, { reason: "not_enough_stock", free: 3 }), "stock")).toBe(
      "Столько свободного товара на складе нет (свободно 3).",
    );
  });

  it("413 прокси без тела — общий текст на трёх языках, без числа", () => {
    const bare = new ApiError(413, "HTTP_413", "x", "bff", {});
    for (const lng of ["ru", "uz", "en"]) {
      const t = i18n.getFixedT(lng, "stock") as unknown as Parameters<typeof actionReason>[0];
      const text = actionReason(t, bare, "stock");
      expect(text).toBe(i18n.getFixedT(lng, "common")("actionError.payload"));
      expect(text).not.toMatch(/\d/);
    }
  });
});
