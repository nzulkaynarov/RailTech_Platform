import { describe, expect, it } from "vitest";

import type { QuoteChecklistLine } from "../../../shared/api/generated/model";
import {
  channelStates,
  checklistItems,
  defaultChannels,
  lateWarning,
  overdueDays,
  redBlockers,
} from "./model";

function line(
  code: QuoteChecklistLine["code"],
  ok: boolean,
  blocking = code !== "due",
): QuoteChecklistLine {
  return { code, ok, blocking, by_name: null, at: null };
}

describe("чек-лист одобрения КП", () => {
  it("блокируют красные визы и маржа; красный срок — не блок", () => {
    const checklist = [
      line("visa_goods", true),
      line("visa_services", false),
      line("margin", false),
      line("due", false),
    ];
    expect(redBlockers(checklist)).toEqual(["visa_services", "margin"]);
    expect(lateWarning(checklist)?.code).toBe("due");
  });

  it("всё зелёное — блокировок и предупреждения нет", () => {
    const checklist = [line("visa_goods", true), line("margin", true), line("due", true)];
    expect(redBlockers(checklist)).toEqual([]);
    expect(lateWarning(checklist)).toBeNull();
  });
});

describe("каналы отправки клиенту", () => {
  it("недоступному каналу — причина словарным ключом; по умолчанию отмечены доступные", () => {
    const states = channelStates({
      contact_name: "Алия Демо",
      telegram: true,
      cabinet: false,
      email: false,
      reasons: { telegram: null, cabinet: "no_cabinet", email: "mail_not_configured" },
    });
    expect(states).toEqual([
      { channel: "telegram", available: true, reason: null },
      { channel: "cabinet", available: false, reason: "no_cabinet" },
      { channel: "email", available: false, reason: "mail_not_configured" },
    ]);
    expect(defaultChannels(states)).toEqual(["telegram"]);
  });

  it("ERP не ответила — все каналы выбираемы", () => {
    const states = channelStates(null);
    expect(states.every((s) => s.available && s.reason === null)).toBe(true);
    expect(defaultChannels(states)).toEqual(["telegram", "cabinet", "email"]);
  });
});

describe("числа в строке маржи чек-листа", () => {
  const margin = { ...line("margin", false), value: "14.96 % < 15 %" };
  const t = (key: string) => (key === "form.checklist.margin" ? "Маржа" : key);
  const date = (value: string) => value;

  it("запятая в ru, точка в en", () => {
    expect(checklistItems([margin], t, date, "ru")[0]?.label).toBe("Маржа · 14,96 % < 15 %");
    expect(checklistItems([margin], t, date, "en")[0]?.label).toBe("Маржа · 14.96 % < 15 %");
  });
});

describe("строка срока клиента в чек-листе", () => {
  const t = (key: string, o?: Record<string, unknown>) =>
    key === "form.checklist.dueLate"
      ? `просрочен на ${String(o?.count)} · ${String(o?.date)}`
      : key === "form.checklist.dueOk"
        ? `выдержан · ${String(o?.date)}`
        : key;
  const date = (value: string) => `д(${value.slice(0, 10)})`;
  const dueLine = (ok: boolean) => ({
    ...line("due", ok),
    value: "готово 06.12.2026, срок 04.12.2026",
  });

  it("просрочен: число дней по дате компании, без «—» из разбора текста сервера", () => {
    const items = checklistItems(
      [dueLine(false)],
      t,
      date,
      "ru",
      { due: "2026-12-04", ready_at: "2026-12-06T11:22:00Z" },
    );
    expect(items).toEqual([{ state: "pending", label: "просрочен на 2 · д(2026-12-04)" }]);
  });

  it("вовремя: одна фраза «выдержан»", () => {
    const items = checklistItems([dueLine(true)], t, date, "ru", {
      due: "2026-12-10",
      ready_at: "2026-12-06T11:22:00Z",
    });
    expect(items).toEqual([{ state: "ok", label: "выдержан · д(2026-12-10)" }]);
  });

  it("срока клиента нет: строки нет", () => {
    const noDue = { ...line("due", true), value: "срок не задан" };
    expect(checklistItems([noDue], t, date, "ru", { due: null, ready_at: null })).toEqual([]);
    expect(checklistItems([noDue], t, date)).toEqual([]);
  });

  it("поздняя ночь по Ташкенту считается следующим днём", () => {
    expect(overdueDays({ due: "2026-12-04", ready_at: "2026-12-04T20:00:00Z" })).toBe(1);
  });
});
