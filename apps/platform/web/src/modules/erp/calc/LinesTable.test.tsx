import { act, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { findUser } from "../../../mocks/fixtures/users";
import { useTablesStore, tableKey } from "../../../shared/ui/DataTable/tableSettings";
import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";

const NUMBER = "ЗВ-2026-097";
const TABLE = `Строки расчёта по заявке ${NUMBER}`;
const HIDEABLE = ["quantity", "stock", "purchase", "client", "margin", "visa", "action"];

setupCalcTests();

async function openTable(email: string) {
  signIn(email);
  renderAt(`/erp/calc/${encodeURIComponent(NUMBER)}`);
  const table = await screen.findByRole("table", { name: TABLE });
  const user = findUser(email);
  if (!user) throw new Error(`no mock user ${email}`);
  return { user, table };
}

function cellsOf(table: HTMLElement, selector: string): HTMLTableCellElement[] {
  return [...table.querySelectorAll<HTMLTableCellElement>(selector)];
}

/** Колонки итогов и их значения — по положению ячейки под заголовком. */
function totalsByColumn(table: HTMLElement): Record<string, string> {
  const heads = cellsOf(table, "thead th");
  const foot = cellsOf(table, "tfoot tr > *");
  expect(foot).toHaveLength(heads.length);
  expect(foot.filter((cell) => cell.hasAttribute("colspan"))).toEqual([]);
  return Object.fromEntries(
    heads.map((head, index) => [
      head.dataset.col ?? "",
      (foot[index]?.textContent ?? "").replace(/\s/g, " "),
    ]),
  );
}

describe("Расчёт · итоги стоят в своих колонках", () => {
  it.each([
    // снабженец: закупка, маржа и склад; бухгалтер: только цены клиенту; гл. инженер: без себестоимости
    ["supply@demo.example", "239 000 000", "Маржа сделки11,9 %"],
    ["accountant@demo.example", "—", "—"],
    ["engineer@demo.example", "—", "—"],
  ])(
    "%s: при любом наборе скрытых колонок",
    async (email, purchase, margin) => {
      const { user, table } = await openTable(email);
      const key = tableKey(user.id, "erp.calc.lines");
      const present = new Set(cellsOf(table, "thead th").map((th) => th.dataset.col));
      const hideable = HIDEABLE.filter((id) => present.has(id));

      for (let mask = 0; mask < 2 ** hideable.length; mask += 1) {
        const hidden = hideable.filter((_, bit) => mask & (1 << bit));
        act(() => {
          useTablesStore.setState({ entries: { [key]: { hidden } } });
        });
        expect(table).toBeInTheDocument();
        const totals = totalsByColumn(table);
        expect(totals.position).toContain("Итого");
        if (!hidden.includes("client")) expect(totals.client).toBe("275 300 000");
        if (!hidden.includes("purchase")) expect(totals.purchase).toBe(purchase);
        if (!hidden.includes("margin")) expect(totals.margin).toBe(margin);
        for (const id of ["quantity", "stock", "visa", "action"]) {
          if (id in totals) expect(totals[id]).toBe("");
        }
      }
      act(() => {
        useTablesStore.setState({ entries: {} });
      });
    },
    60_000,
  );

  it("закрытая строка показывает числа текстом, а не серые поля", async () => {
    const { table } = await openTable("accountant@demo.example");
    expect(within(table).queryAllByLabelText(/^(Количество|Цена клиенту|Закупка)/)).toEqual([]);
    expect(within(table).getByText("275 300 000", { exact: false })).toBeVisible();
  });
});
