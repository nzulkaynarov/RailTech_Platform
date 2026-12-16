import { describe, expect, it } from "vitest";

import { ApiError } from "../../../shared/api/errors";
import type { ClientContactView } from "../../../shared/api/generated/model";
import {
  type RequestContext,
  emptyRequestForm,
  inviteChannelChanged,
  inviteTarget,
  toRequestPayload,
} from "./formModel";

const KEY = "11111111-1111-4111-8111-111111111111";

function contact(changes: Partial<ClientContactView>): ClientContactView {
  return {
    id: 1,
    name: "Демо Контакт",
    position: null,
    phone: null,
    email: null,
    telegram: null,
    channels: [],
    preferred_channel: null,
    is_primary: true,
    ...changes,
  };
}

const NEW_PERSON = {
  newName: "Новый Человек",
  newEmail: "",
  leadTelegram: null,
  useLeadTelegram: false,
};

describe("OUTBOX-INVITE-2: кому и по какому каналу уйдёт приглашение", () => {
  it("основной контакт клиента: почта и мессенджер — оба; выбранный канал контакта важнее", () => {
    const both = contact({ email: "a@demo.example", channels: ["email", "telegram"] });
    expect(inviteTarget({ contacts: [both], ...NEW_PERSON }).via).toBe("both");
    expect(
      inviteTarget({ contacts: [{ ...both, preferred_channel: "email" }], ...NEW_PERSON }).via,
    ).toBe("email");
    expect(
      inviteTarget({
        contacts: [contact({ email: "a@demo.example", channels: ["email"] })],
        ...NEW_PERSON,
      }).via,
    ).toBe("email");
    expect(
      inviteTarget({ contacts: [contact({ channels: ["telegram"] })], ...NEW_PERSON }).via,
    ).toBe("telegram");
  });

  it("приглашение идёт основному контакту, а не выбранному в форме", () => {
    const target = inviteTarget({
      contacts: [
        contact({ id: 2, name: "Не основной", is_primary: false, email: "x@demo.example" }),
        contact({ id: 1, name: "Основной", email: "main@demo.example", channels: ["email"] }),
      ],
      ...NEW_PERSON,
    });
    expect(target).toMatchObject({ name: "Основной", email: "main@demo.example", via: "email" });
  });

  it("нового человека берём из формы: его почта и Telegram лида, если отмечен", () => {
    const base = { contacts: [], newName: "Новый", leadTelegram: "demo_user" };
    expect(inviteTarget({ ...base, newEmail: "n@demo.example", useLeadTelegram: false }).via).toBe(
      "email",
    );
    expect(inviteTarget({ ...base, newEmail: "", useLeadTelegram: true })).toMatchObject({
      via: "telegram",
      telegram: "@demo_user",
    });
    expect(inviteTarget({ ...base, newEmail: "n@demo.example", useLeadTelegram: true }).via).toBe(
      "both",
    );
  });

  it("без адреса и мессенджера канала нет — приглашать некуда", () => {
    expect(inviteTarget({ contacts: [contact({})], ...NEW_PERSON }).via).toBeNull();
    expect(inviteTarget({ contacts: [], ...NEW_PERSON }).via).toBeNull();
  });

  it("подтверждённый канал уходит в теле; без него и при выключенном приглашении поля нет", () => {
    const ctx: RequestContext = {
      lead: null,
      leadChannel: null,
      leadTelegram: null,
      consentGiven: true,
      contacts: [],
    };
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
