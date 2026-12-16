import { describe, expect, it } from "vitest";

import { ApiError } from "../../../shared/api/errors";
import {
  type RequestContext,
  type RequestFormState,
  emptyRequestForm,
  inviteChannelChanged,
  toInvitePreviewPayload,
  toInviteTarget,
  toRequestPayload,
} from "./formModel";

const KEY = "11111111-1111-4111-8111-111111111111";

const CTX: RequestContext = {
  lead: null,
  leadChannel: null,
  leadTelegram: null,
  consentGiven: true,
  contacts: [],
};

describe("OUTBOX-INVITE-2: окно показывает ответ CRM, а не свои догадки", () => {
  it("получатель и канал берутся из ответа как есть (Telegram без @имени — канал есть, подписи нет)", () => {
    expect(
      toInviteTarget({
        applies: true,
        name: "Демо Контакт",
        email: "a@demo.example",
        telegram: null,
        channel: "both",
      }),
    ).toEqual({ name: "Демо Контакт", email: "a@demo.example", telegram: null, via: "both" });
    expect(
      toInviteTarget({ applies: true, name: null, email: null, telegram: "@demo", channel: null }),
    ).toEqual({ name: "", email: null, telegram: "@demo", via: null });
  });

  it("тело запроса получателя — те же лид, контакт и согласие, что уйдут в заявке, без текста и письма", () => {
    const state = {
      ...emptyRequestForm(),
      fullName: "Новый Человек",
      email: "n@demo.example",
      company: { name: "Демо Логистик", inn: null },
      consentMarked: true,
    } as unknown as RequestFormState;
    const payload = toInvitePreviewPayload(state, {
      ...CTX,
      lead: "L-2041",
      consentGiven: false,
    });
    expect(payload).toMatchObject({
      lead: "L-2041",
      contact: { full_name: "Новый Человек", email: "n@demo.example" },
      company: { name: "Демо Логистик" },
      consent: { method: "phone" },
    });
    expect(payload).not.toHaveProperty("summary");
    expect(payload).not.toHaveProperty("letter_file_id");
    expect(payload).not.toHaveProperty("request_key");
  });

  it("подтверждённый канал уходит в теле; без него и при выключенном приглашении поля нет", () => {
    const ctx = CTX;
    const state = emptyRequestForm();
    expect(toRequestPayload(state, { ...ctx, inviteChannel: "both" }, KEY).invite_channel).toBe(
      "both",
    );
    expect(toRequestPayload(state, ctx, KEY).invite_channel).toBeUndefined();
    const off = toRequestPayload(state, { ...ctx, invite: false, inviteChannel: "both" }, KEY);
    expect(off.invite).toBe(false);
    expect(off.invite_channel).toBeUndefined();
  });
});

describe("OUTBOX-INVITE-2: 409 «канал сменился» или «адреса нет»", () => {
  const conflict = (details: Record<string, unknown>) =>
    new ApiError(409, "CONFLICT", "conflict", "bff", details);

  it("current_channel задан и отличается от отправленного — канал сменился", () => {
    const error = conflict({ reason: "contact_channel_required", current_channel: "email" });
    expect(inviteChannelChanged(error, "telegram")).toBe(true);
  });

  it("current_channel пуст — адреса нет, прежнее сообщение", () => {
    const error = conflict({ reason: "contact_channel_required", current_channel: null });
    expect(inviteChannelChanged(error, "telegram")).toBe(false);
  });

  it("без current_channel или с другой причиной — не наш случай", () => {
    expect(inviteChannelChanged(conflict({ reason: "contact_channel_required" }), "email")).toBe(
      false,
    );
    expect(
      inviteChannelChanged(
        conflict({ reason: "request_key_reused", current_channel: "email" }),
        "telegram",
      ),
    ).toBe(false);
  });
});
