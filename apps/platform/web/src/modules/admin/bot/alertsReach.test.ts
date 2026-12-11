import { describe, expect, it } from "vitest";

import { hasNoAlertPath } from "./alertsReach";

const ON = {
  telegram_admins: true,
  telegram_channel: "fallback",
  email_admins: true,
  extra_emails: [],
  repeat_minutes: 60,
};
const OFF = { ...ON, telegram_admins: false, telegram_channel: "never", email_admins: false };

describe("hasNoAlertPath", () => {
  it("все пути выключены — путей нет", () => {
    expect(hasNoAlertPath(OFF)).toBe(true);
  });
  it.each([
    ["личные сообщения", { telegram_admins: true }],
    ["канал: запасной", { telegram_channel: "fallback" }],
    ["канал: всегда", { telegram_channel: "always" }],
    ["почта админам", { email_admins: true }],
    ["дополнительный адрес", { extra_emails: ["a@example.com"] }],
  ])("путь включён: %s", (_name, patch) => {
    expect(hasNoAlertPath({ ...OFF, ...patch })).toBe(false);
  });
  it("форма ещё не прочитана — предупреждения нет", () => {
    expect(hasNoAlertPath(undefined)).toBe(false);
  });
});
