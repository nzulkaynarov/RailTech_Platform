import { describe, expect, it } from "vitest";

import { daysUntil, deadlineState, positiveOrNull, textOrDash, todayLabel } from "./format";

describe("todayLabel", () => {
  const moment = new Date("2026-10-22T10:00:00Z");

  it("«четверг, 22 октября 2026» по-русски, без «г.»", () => {
    expect(todayLabel("ru", moment)).toBe("четверг, 22 октября 2026");
  });

  it("берёт часовой пояс компании: 23:30 UTC — уже следующий день в Ташкенте", () => {
    expect(todayLabel("ru", new Date("2026-10-22T23:30:00Z"))).toBe("пятница, 23 октября 2026");
  });

  it("uz — латиница без «M10» и английских дней, день считается в поясе компании", () => {
    expect(todayLabel("uz", new Date("2026-10-28T10:00:00Z"))).toBe("28-oktabr 2026, chorshanba");
    expect(todayLabel("uz", new Date("2026-12-31T20:00:00Z"))).toBe("1-yanvar 2027, juma");
  });

  it("поддерживает en и uz", () => {
    expect(todayLabel("en", moment)).toContain("22 October 2026");
    expect(todayLabel("uz", moment)).toBe("22-oktabr 2026, payshanba");
  });
});

describe("пустое и нули (§17.8)", () => {
  it("positiveOrNull: ноль, пусто и не число — null", () => {
    expect(positiveOrNull(0)).toBeNull();
    expect(positiveOrNull(null)).toBeNull();
    expect(positiveOrNull("")).toBeNull();
    expect(positiveOrNull("abc")).toBeNull();
    expect(positiveOrNull("3")).toBe(3);
  });
  it("textOrDash: пробелы и null — «—»", () => {
    expect(textOrDash("  ")).toBe("—");
    expect(textOrDash(undefined)).toBe("—");
    expect(textOrDash("Директор")).toBe("Директор");
  });
});

describe("срок в днях: сегодня, прошлое, будущее (§17.8)", () => {
  // 14 октября 2026, 12:00 по Ташкенту
  const now = new Date("2026-10-14T07:00:00Z").getTime();

  it("срок сегодня — «today», а не «через 0 дн.»", () => {
    expect(deadlineState(daysUntil("2026-10-14", now))).toBe("today");
    expect(deadlineState(daysUntil("2026-10-14T23:00:00+05:00", now))).toBe("today");
  });
  it("прошедший срок — «overdue»", () => {
    expect(deadlineState(daysUntil("2026-10-13", now))).toBe("overdue");
    expect(deadlineState(-30)).toBe("overdue");
  });
  it("будущий срок — «upcoming»", () => {
    expect(deadlineState(daysUntil("2026-10-15", now))).toBe("upcoming");
    expect(deadlineState(14)).toBe("upcoming");
  });
});
