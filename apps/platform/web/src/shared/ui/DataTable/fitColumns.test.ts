import { describe, expect, it } from "vitest";

import { PERSON_MAX, fitHidden, growPeople } from "./fitColumns";

const WIDTH: Record<string, number> = { name: 300, kind: 160, unit: 160, vat: 160, docs: 130 };
const PRIORITY: Record<string, number> = { unit: 4, vat: 3, docs: 2 };
const widthOf = (id: string) => WIDTH[id] ?? 0;
const priorityOf = (id: string) => PRIORITY[id] ?? 0;
const IDS = ["name", "kind", "unit", "vat", "docs"];

describe("fitHidden", () => {
  it("ширина неизвестна (0): ничего не прячем", () => {
    expect(fitHidden(IDS, widthOf, priorityOf, 0)).toEqual([]);
  });

  it("помещается: ничего не прячем", () => {
    expect(fitHidden(IDS, widthOf, priorityOf, 910)).toEqual([]);
  });

  it("не помещается: уходят вторичные по убыванию приоритета, пока не поместится", () => {
    expect(fitHidden(IDS, widthOf, priorityOf, 800)).toEqual(["unit"]);
    expect(fitHidden(IDS, widthOf, priorityOf, 700)).toEqual(["unit", "vat"]);
  });

  it("столбцы без приоритета не прячутся, даже если не помещаются", () => {
    expect(fitHidden(IDS, widthOf, priorityOf, 100)).toEqual(["unit", "vat", "docs"]);
  });
});

describe("growPeople", () => {
  const person = (id: string) => id.startsWith("who");

  it("grows up to the shared maximum while the flexible column keeps its minimum", () => {
    expect(
      growPeople([108, null, 136, 56], ["n", "subject", "who", "go"], person, 1200, 220),
    ).toEqual([108, null, PERSON_MAX, 56]);
  });

  it("takes only what is spare and shares it between person columns", () => {
    // 1000 - (100 + 136 + 136 + 200) = 428 spare, 64 each to the maximum
    expect(growPeople([100, null, 136, 136], ["n", "s", "who", "who2"], person, 612, 200)).toEqual([
      100,
      null,
      156,
      156,
    ]);
  });

  it("changes nothing in a narrow table, before the frame is measured or without a person", () => {
    expect(growPeople([500, null, 136], ["n", "s", "who"], person, 700, 220)).toEqual([
      500,
      null,
      136,
    ]);
    expect(growPeople([100, 136], ["n", "who"], person, 0, 220)).toEqual([100, 136]);
    expect(growPeople([100, null], ["n", "s"], person, 2000, 220)).toEqual([100, null]);
  });

  it("never narrows a column that is wider than the maximum", () => {
    expect(growPeople([260, null], ["who", "s"], person, 2000, 220)).toEqual([260, null]);
  });
});
