import { describe, expect, it } from "vitest";

import { legacyKindSearch, parseCounterpartyView, shownViews } from "./counterpartyViews";

const counts = {
  all: 5,
  clients: 3,
  partners: 2,
  do_not_work: 0,
  test: null,
  waiting: 4,
};

describe("виды таблицы контрагентов", () => {
  it("показываются виды с числом; null — вида нет у этой роли", () => {
    expect(shownViews(counts)).toEqual(["all", "clients", "partners", "do_not_work", "waiting"]);
    expect(shownViews({ ...counts, all: null, clients: null })).toEqual([
      "partners",
      "do_not_work",
      "waiting",
    ]);
    expect(shownViews(undefined)).toEqual([]);
  });

  it("вид из адреса: чужой и неизвестный — первый показываемый", () => {
    const shown = shownViews({ ...counts, all: null, clients: null });
    expect(parseCounterpartyView("waiting", shown)).toBe("waiting");
    expect(parseCounterpartyView("clients", shown)).toBe("partners");
    expect(parseCounterpartyView("nonsense", shown)).toBe("partners");
    expect(parseCounterpartyView(null, [])).toBe("all");
  });

  it("старый ?kind= переезжает: обе очереди — в «Ждут решения», остальное сохраняется", () => {
    expect(legacyKindSearch(new URLSearchParams("kind=applications"))).toBe("?view=waiting");
    expect(legacyKindSearch(new URLSearchParams("kind=bank_changes&q=a"))).toBe(
      "?q=a&view=waiting",
    );
    expect(legacyKindSearch(new URLSearchParams("kind=partners"))).toBe("?view=partners");
    expect(legacyKindSearch(new URLSearchParams("kind=all"))).toBe("");
    expect(legacyKindSearch(new URLSearchParams("view=clients"))).toBeUndefined();
  });
});
