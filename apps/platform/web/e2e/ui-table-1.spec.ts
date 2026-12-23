import { type Page, expect, test } from "@playwright/test";

import { companyYear, loginAndWait, spaGoto } from "./support/app";

// UI-TABLE-1: у числового столбца заголовок и значения стоят по одному правому краю, ничего не выезжает в отступ ячейки.
// Суммы — двенадцать знаков с валютой: самое длинное, что таблица обязана вместить.
const YEAR = String(companyYear());
const MONEY = "987654321000.00";

async function longSums(page: Page): Promise<void> {
  await page.addInitScript((money) => {
    // В этом проекте типы e2e без DOM: подмена ответа MSW выполняется в странице.
    const scope = globalThis as unknown as {
      fetch: (...args: unknown[]) => Promise<Response>;
    };
    const real = scope.fetch.bind(scope);
    scope.fetch = async (...args: unknown[]) => {
      const response = await real(...args);
      const input = args[0] as string | { url: string; method: string };
      const url = typeof input === "string" ? input : input.url;
      const method = typeof input === "string" ? "GET" : input.method;
      const path = url.split("?")[0] ?? "";
      const calc = /\/erp\/calc\/[^/]+$/.test(path);
      const order = /\/erp\/stock\/orders\/[^/]+$/.test(path);
      if (!(calc || order) || method !== "GET" || !response.ok) return response;
      const body = (await response.json()) as {
        total?: string;
        totals?: { client?: string; purchase?: string };
        lines: { unit_price?: string; line_total?: string }[];
      };
      if (calc && body.totals) {
        body.totals.client = money;
        if (body.totals.purchase) body.totals.purchase = money;
      }
      if (order) {
        body.total = money;
        for (const line of body.lines) {
          line.unit_price = money;
          line.line_total = money;
        }
      }
      return new Response(JSON.stringify(body), { status: 200, headers: response.headers });
    };
  }, MONEY);
}

/** Числовые ячейки, у которых правый край содержимого расходится с правым краем заголовка столбца больше чем на 1 px. */
const MISALIGNED = `Array.from(document.querySelectorAll("table.pf-dt-table")).flatMap((table) => {
  const right = (cell) => {
    const rects = [];
    const walk = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
    for (let node = walk.nextNode(); node; node = walk.nextNode()) {
      if (!node.textContent.trim() || node.parentElement.closest(".pf-sr-only, .ant-input-number, .ant-select")) continue;
      // у обрезанной многоточием строки прямоугольники текста длиннее видимого: край — у самого блока
      const clipped = node.parentElement.closest(".pf-line-clip");
      if (clipped) { rects.push(clipped.getBoundingClientRect()); continue; }
      const range = document.createRange();
      range.selectNodeContents(node);
      rects.push(...range.getClientRects());
    }
    cell.querySelectorAll(".ant-input-number, .ant-select").forEach((el) => rects.push(el.getBoundingClientRect()));
    return rects.length ? Math.max(...rects.map((r) => r.right)) : null;
  };
  const heads = Array.from(table.querySelectorAll(":scope > thead th"));
  return Array.from(table.querySelectorAll(":scope > tbody > tr, :scope > tfoot > tr")).flatMap((row) =>
    Array.from(row.children).flatMap((cell, index) => {
      if (!cell.classList.contains("pf-col-num")) return [];
      const head = right(heads[index]);
      const value = right(cell);
      const spills = cell.scrollWidth > cell.clientWidth;
      if (value === null || (!spills && Math.abs(head - value) <= 1)) return [];
      return [heads[index].textContent + ": " + cell.textContent + " (" + Math.round(value - head) + " px)"];
    }),
  );
})`;

const SCREENS = [
  { name: "расчёт", path: `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}` },
  { name: "заказ партнёру", path: `/erp/stock/${encodeURIComponent(`ЗП-${YEAR}-029`)}` },
];

for (const screen of SCREENS) {
  for (const width of [1512, 1280]) {
    test(`числа под своими заголовками: ${screen.name}, ${String(width)}`, async ({ page }) => {
      test.skip(test.info().project.name !== "chromium", "таблица есть только на широком экране");
      await page.setViewportSize({ width, height: 900 });
      await longSums(page);
      await loginAndWait(page, "supply@demo.example");
      for (const panel of ["closed", "open"]) {
        await spaGoto(page, `${screen.path}?panel=${panel}`);
        await expect(page.getByText("987 654 321 000").first()).toBeVisible();
        await expect
          .poll(() => page.evaluate<string[]>(MISALIGNED), { message: `панель: ${panel}` })
          .toEqual([]);
      }
    });
  }
}
