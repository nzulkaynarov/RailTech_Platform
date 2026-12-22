import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { pickAddressee } from "./support/fields";

// PO-DRAFT-1: «Дефицита нет» называет заказ, по которому уже идёт товар заявки, и открывает его.
const SHORTAGE = "/erp/stock/new?mode=shortage&request=ЗВ-2026-097";

async function createFromRequest(page: Page): Promise<void> {
  await spaGoto(page, SHORTAGE);
  await expect(page.getByRole("radio", { name: "На дефицит заявки" })).toBeChecked();
  await pickAddressee(page, "Сталь", "ООО «Вымышленная Сталь»", "Партнёр");
  await page.getByRole("button", { name: "Создать черновик" }).click();
}

/** Копии созданного черновика в состоянии моков склада: отказ называет три заказа. */
async function addTwoOrders(page: Page, number: string): Promise<string[]> {
  const head = number.slice(0, number.lastIndexOf("-") + 1);
  const next = Number(number.slice(head.length));
  const numbers = [1, 2].map((n) => `${head}${String(next + n).padStart(3, "0")}`);
  // строкой, как в support/app: у e2e нет типов DOM
  await page.evaluate(`(() => {
    const key = "rt-pf-mock-stock-v1";
    const state = JSON.parse(window.localStorage.getItem(key));
    const order = state.orders.find((o) => o.number === ${JSON.stringify(number)});
    for (const [i, copy] of ${JSON.stringify(numbers)}.entries()) {
      state.orders.push({ ...order, id: order.id + 1000 + i, number: copy });
    }
    window.localStorage.setItem(key, JSON.stringify(state));
  })()`);
  return numbers;
}

for (const width of [1512, 1280, 390]) {
  test(`отказ «Дефицита нет» ведёт к заказу, ${String(width)} px`, async ({ page, isMobile }) => {
    test.skip(isMobile, "ширины задаёт сам сценарий");
    await page.setViewportSize({ width, height: 900 });
    await loginAndWait(page, "supply@demo.example");
    await createFromRequest(page);
    await expect(page).toHaveURL(/\/erp\/stock\/(?!new)[^/?]+$/);
    const number = decodeURIComponent(new URL(page.url()).pathname.split("/").pop() ?? "");

    // обычный случай — по заказу на поставщика: добавляем к черновику ещё два таких же с соседними номерами
    const numbers = await addTwoOrders(page, number);

    await createFromRequest(page);
    await expect(page.getByRole("alert")).toContainText("Дефицита нет");
    for (const other of numbers) {
      await expect(page.getByRole("link", { name: `Открыть ${other}` })).toBeVisible();
    }
    const link = page.getByRole("link", { name: `Открыть ${number}` });
    await expect(link).toBeVisible();
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    if (dir) {
      await expect(page.getByText(`Создан черновик ${number}`)).toHaveCount(0);
      await page.screenshot({ path: `${dir}/no-shortage-${String(width)}.png`, fullPage: true });
    }
    await expectNoViolations(page, `отказ с заказом, ${String(width)} px`);

    await link.click();
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${number}` }),
    ).toBeVisible();
  });
}
