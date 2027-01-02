import { describe, expect, it } from "vitest";

import type { LeadRow } from "../../../shared/api/generated/model";
import {
  DEFAULT_LEAD_VIEW,
  legacyLeadsSearch,
  parseLeadView,
  visibleLeadViews,
  waitMinutes,
} from "./views";

const NOW = Date.parse("2026-12-01T12:00:00Z");

function row(over: Partial<LeadRow>): LeadRow {
  return {
    lead: "L-2041",
    name: "Азиз Демо",
    status: "dialog",
    channel: "web",
    language: "ru",
    assigned: null,
    need: null,
    last_message_at: "2026-12-01T11:50:00Z",
    waiting_since: "2026-12-01T10:20:00Z",
    unread: false,
    handoff_open: false,
    overdue: false,
    client_id: null,
    ...over,
  };
}

describe("виды списка лидов — адрес (ЛИД-2)", () => {
  it("вид из адреса; неизвестный или пустой — «Ждут ответа»", () => {
    expect(DEFAULT_LEAD_VIEW).toBe("waiting");
    expect(parseLeadView(null)).toBe("waiting");
    expect(parseLeadView("nope")).toBe("waiting");
    for (const view of ["waiting", "mine", "unassigned", "overdue", "all", "closed", "team"]) {
      expect(parseLeadView(view)).toBe(view);
    }
  });

  it.each([
    ["scope=waiting", "?view=waiting"],
    ["scope=waiting&lead=L-2041", "?lead=L-2041&panel=open&tab=dialog"],
    ["lead=L-2041&chat=1", "?lead=L-2041&panel=open&tab=dialog"],
    ["view=mine&lead=L-2041&chat=1&q=a", "?view=mine&lead=L-2041&q=a&panel=open&tab=dialog"],
    ["lead=L-2041&panel=open&tab=card", "?lead=L-2041&panel=open&tab=lead"],
    ["scope=overdue", "?view=overdue"],
    ["scope=mine&channel=web&q=a", "?channel=web&q=a&view=mine"],
    ["scope=all&status=new", "?status=new&view=all"],
    ["scope=junk", ""],
  ])("старый адрес ?%s → %s", (old, expected) => {
    expect(legacyLeadsSearch(new URLSearchParams(old))).toBe(expected);
  });

  it("адрес без `scope`, `chat` и старой вкладки — действующий", () => {
    expect(
      legacyLeadsSearch(new URLSearchParams("lead=L-2041&panel=open&tab=dialog")),
    ).toBeUndefined();
    expect(legacyLeadsSearch(new URLSearchParams("tab=card"))).toBeUndefined();
    expect(legacyLeadsSearch(new URLSearchParams("view=mine&status=new"))).toBeUndefined();
    expect(legacyLeadsSearch(new URLSearchParams(""))).toBeUndefined();
  });
});

describe("колонка «Ждёт»", () => {
  it("минуты с `waiting_since` строки — факт CRM, вид списка на него не влияет", () => {
    expect(waitMinutes(row({}), NOW)).toBe(100);
    expect(waitMinutes(row({ unread: true, handoff_open: true }), NOW)).toBe(100);
  });
  it("не ждёт — прочерк, даже с новым сообщением или открытой передачей", () => {
    expect(waitMinutes(row({ waiting_since: null }), NOW)).toBeNull();
    expect(waitMinutes(row({ waiting_since: null, unread: true }), NOW)).toBeNull();
    expect(waitMinutes(row({ waiting_since: null, handoff_open: true }), NOW)).toBeNull();
  });
});

describe("вид «Команда» (ЛИД-4)", () => {
  const counts = { waiting: 1, mine: 1, unassigned: 0, overdue: 0, all: 2, closed: 0 };

  it("есть в ряду только когда число пришло: у сотрудника без зоны оно null", () => {
    expect(visibleLeadViews({ ...counts, team: 3 })).toContain("team");
    expect(visibleLeadViews({ ...counts, team: 0 })).toContain("team");
    expect(visibleLeadViews({ ...counts, team: null })).not.toContain("team");
    expect(visibleLeadViews(counts)).not.toContain("team");
    expect(visibleLeadViews(undefined)).not.toContain("team");
  });
});
