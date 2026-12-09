import { describe, expect, it } from "vitest";

import type { LeadCard } from "../../../shared/api/generated/model";
import { replyDivergence } from "./replyChannel";

function card(over: Partial<LeadCard>): LeadCard {
  return {
    contacts: { telegram: null, phone: null, email: "a@example.org", company: null },
    reply_via: "email",
    reply_to: null,
    ...over,
  } as LeadCard;
}

describe("replyDivergence: выбор клиента и решение CRM", () => {
  it("нет выбора или совпало — пояснения нет", () => {
    expect(replyDivergence(card({}))).toBeNull();
    expect(replyDivergence(card({ reply_to: "email" }))).toBeNull();
  });

  it("выбрал бота, бот не открыт — отдельная причина", () => {
    expect(replyDivergence(card({ reply_to: "telegram" }))).toEqual({
      key: "telegramNotOpened",
      via: "email",
    });
  });

  it("бот открыт, но ответ уходит иначе — общее пояснение", () => {
    const withBot = { telegram: "x", phone: null, email: "a@example.org", company: null };
    expect(replyDivergence(card({ reply_to: "telegram", contacts: withBot }))).toEqual({
      key: "other",
      chosen: "telegram",
      via: "email",
    });
    expect(replyDivergence(card({ reply_to: "email", reply_via: "telegram" }))).toEqual({
      key: "other",
      chosen: "email",
      via: "telegram",
    });
  });

  it("отвечать некуда", () => {
    expect(replyDivergence(card({ reply_to: "email", reply_via: null }))).toEqual({
      key: "none",
      chosen: "email",
    });
  });
});
