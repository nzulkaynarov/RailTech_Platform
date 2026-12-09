import { describe, expect, it } from "vitest";

import { imapHealth } from "./imapHealth";

const NOW = Date.parse("2026-12-09T12:00:00Z");
const ago = (min: number) => new Date(NOW - min * 60_000).toISOString();

describe("imapHealth: «Состояние» приёма почты", () => {
  it("не настроен — off", () => {
    expect(imapHealth({ configured: false, last_ok_at: null, last_error_kind: null }, NOW)).toBe(
      "off",
    );
  });
  it("сбоя нет — ok", () => {
    expect(imapHealth({ configured: true, last_ok_at: ago(1), last_error_kind: null }, NOW)).toBe(
      "ok",
    );
  });
  it("сбой сети, удачный опрос 5 минут назад — ещё ok", () => {
    expect(
      imapHealth({ configured: true, last_ok_at: ago(5), last_error_kind: "unavailable" }, NOW),
    ).toBe("ok");
  });
  it("сбой сети, удачного опроса не было больше 15 минут — failing", () => {
    expect(
      imapHealth({ configured: true, last_ok_at: ago(16), last_error_kind: "unavailable" }, NOW),
    ).toBe("failing");
  });
  it("сбой сети без единого удачного опроса — failing", () => {
    expect(
      imapHealth({ configured: true, last_ok_at: null, last_error_kind: "unavailable" }, NOW),
    ).toBe("failing");
  });
  it("неверный пароль — failing сразу, как бы свежо ни было время удачного опроса", () => {
    expect(
      imapHealth({ configured: true, last_ok_at: ago(1), last_error_kind: "auth_failed" }, NOW),
    ).toBe("failing");
  });
});
