import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";

// UI-TABLE-1 (часть 2): цены КП не уезжают за экран, а подпись партнёра под закупкой не заезжает на соседнюю колонку.
const QUOTE = `/eds/drafts/${encodeURIComponent("КП-2026/115")}`;
const CALC = `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}`;

/** Элементы, чей правый или левый край вышел за рамку предка `frame` больше чем на 1 px. */
const spills = (
  selector: string,
  frame: string,
) => `Array.from(document.querySelectorAll(${JSON.stringify(selector)}))
  .filter((el) => {
    const box = el.getBoundingClientRect();
    const outer = el.closest(${JSON.stringify(frame)}).getBoundingClientRect();
    return box.width > 0 && (box.left < outer.left - 1 || box.right > outer.right + 1);
  })
  .map((el) => el.textContent)`;

/** Разные высоты кнопок (кроме ссылок и значков) и выборов в строках расчёта. */
const HEIGHTS = `Array.from(new Set(Array.from(document.querySelectorAll(
  ".pf-calc-visa .ant-btn, .pf-stock-reserve .ant-btn:not(.ant-btn-text), .pf-calc-currency, .pf-calc-unit",
)).map((el) => Math.round(el.getBoundingClientRect().height)).filter((h) => h > 0)))`;

test.describe("КП и расчёт: цифры и подписи в своих рамках", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("КП на телефоне: цена и сумма на экране карточками", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, QUOTE);
    const lines = page.getByRole("list", { name: "Состав КП" });
    await expect(lines.getByText("Сумма").first()).toBeVisible();
    await expect
      .poll(() => page.evaluate<string[]>(spills(".pf-dt-card-fields > dd", ".ant-card")))
      .toEqual([]);
  });

  test("КП на 1280 с боковой панелью: столбец «Сумма» в рамке и последний", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `${QUOTE}?panel=open`);
    const table = page.getByRole("table", { name: "Состав КП" });
    await expect(table.getByRole("columnheader").last()).toHaveText("Сумма");
    await expect
      .poll(() => page.evaluate<string[]>(spills("table.pf-dt-table th", ".ant-card")))
      .toEqual([]);
  });

  for (const width of [1512, 1280]) {
    test(`расчёт, ${String(width)} с панелью: подпись партнёра в своей ячейке`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, `${CALC}?panel=open`);
      await expect(page.getByTestId("partner-source").first()).toBeVisible();
      await expect
        .poll(() => page.evaluate<string[]>(spills(".pf-calc-partner-line", "td")))
        .toEqual([]);
    });
  }

  // UI-TABLE-1: поля, выборы и кнопки строки расчёта одной высоты (стандарт интерфейса §4)
  for (const width of [1512, 1280, 390]) {
    test(`расчёт, ${String(width)}: кнопки и выборы строки высотой 32 px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, CALC);
      await expect(page.getByRole("button", { name: /^Подтвердить строку/ }).first()).toBeVisible();
      await expect.poll(() => page.evaluate<number[]>(HEIGHTS)).toEqual([32]);
    });
  }
});
