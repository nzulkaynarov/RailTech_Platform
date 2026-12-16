import i18n from "i18next";
import { describe, expect, it } from "vitest";

import { ApiError } from "../../../shared/api/errors";
import { actionError, noteText } from "./labels";

const t = i18n.t.bind(i18n);

describe("noteText: коды старых заметок CRM словами", () => {
  it("стадия прежнего лида и номер", () => {
    expect(noteText(t, "Этот человек уже обращался: прежний лид №6 (стадия «lost»).")).toBe(
      "Этот человек уже обращался: прежний лид L-0006 (стадия «Отказ»).",
    );
  });
  it("источник заявки и итог сделки", () => {
    expect(noteText(t, "В бэк-офисе создана заявка D-1 (источник: crm).")).toBe(
      "В бэк-офисе создана заявка D-1 (источник: лид).",
    );
    expect(noteText(t, "Сделка «A» закрыта отказом (lost). Причина: цена.")).toBe(
      "Сделка «A» закрыта отказом. Причина: цена.",
    );
    expect(noteText(t, "Стадия сделки в бэк-офисе: open → won")).toBe(
      "Стадия сделки в бэк-офисе: открыта → выиграна",
    );
  });
  it("стадии контракта словами, неизвестный код — нейтральным словом", () => {
    expect(noteText(t, "Стадия сделки в бэк-офисе: quoting → quote_sent")).toBe(
      "Стадия сделки в бэк-офисе: расчёт КП → КП клиенту",
    );
    expect(noteText(t, "Стадия сделки в бэк-офисе: quoting → warp (причина)")).toBe(
      "Стадия сделки в бэк-офисе: расчёт КП → другое (причина)",
    );
    expect(noteText(t, "(источник: fax)")).toBe("(источник: другое)");
  });
  it("новые заметки словами не меняются", () => {
    const fresh = "прежний лид L-0006 (стадия «Отказ»); (источник: лид)";
    expect(noteText(t, fresh)).toBe(fresh);
  });
});

describe("actionError: отказ «лида ведёт другой»", () => {
  it("называет, кто ведёт и кто может передать или забрать", () => {
    const error = new ApiError(403, "FORBIDDEN", "x", "crm", {
      reason: "not_lead_owner",
      assigned_user_name: "Тимур Коллегин",
      who_can: [
        { id: 1, name: "Тимур Коллегин" },
        { id: 2, name: "Анвар Директоров" },
      ],
    });
    expect(actionError(t, error)).toBe(
      "Лида ведёт Тимур Коллегин. Это делает: Тимур Коллегин, Анвар Директоров",
    );
  });
  it("без имени — прежний текст", () => {
    const error = new ApiError(403, "FORBIDDEN", "x", "crm", { reason: "not_lead_owner" });
    expect(actionError(t, error)).toBe("Диалог ведёт другой сотрудник");
  });
});
