import { expect, test, type Page } from "@playwright/test";

import { chooseOrAddAddressee } from "./support/fields";
import { companyYear, loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ЗАКАЗ-3, результат: черновики после принятого КП и после «Заказать недостающее» — откуда у каждой строки цена.
// Заказ «На дефицит» создаётся живым сценарием на моках; черновики принятого КП (с поставщиком и без) кладутся в
// хранилище мока — так выглядит склад после принятия КП. Снимки 1512 и 390 и axe — docs/screens/manualprice.
const YEAR = String(companyYear());
const SHORTAGE_ORDER = `ЗП-${YEAR}-030`;
const NO_SUPPLIER_ORDER = `ЗП-${YEAR}-031`;
const SUPPLIER_ORDER = `ЗП-${YEAR}-032`;
const WIDTHS = [1512, 390] as const;

async function shot(page: Page, name: string, width: number): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  // боковая панель «Сведения» сужает таблицу строк и прячет итог — на снимке строки полностью
  const hide = page.getByRole("button", { name: "Скрыть панель" });
  if (await hide.isVisible()) await hide.click();
  await page.mouse.move(700, 700);
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
  if (width > 600) return;
  // на телефоне таблица строк прокручивается вбок: второй снимок — колонки цены и суммы
  const moved = await page.evaluate(`(() => {
    let moved = false;
    for (const el of document.querySelectorAll("main *")) {
      if (el.scrollWidth > el.clientWidth + 4 && getComputedStyle(el).overflowX !== "visible") {
        el.scrollLeft = el.scrollWidth;
        moved = true;
      }
    }
    return moved;
  })()`);
  if (!moved) return;
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${dir}/${name}-scrolled-${String(width)}.png`, fullPage: true });
}

/** Черновики принятого КП: смесь строк (цена партнёра, цена руками из расчёта, цена введена в заказе) и без поставщика. */
async function seedAcceptedQuoteDrafts(page: Page): Promise<void> {
  await page.evaluate(`(() => {
    const key = "rt-pf-mock-stock-v1";
    const state = JSON.parse(window.localStorage.getItem(key));
    const at = new Date().toISOString();
    const log = [{ kind: "created", at, by: "Демо Снабженцев", detail: null }];
    const base = { expectedDate: null, note: "", currency: "UZS", createdAt: at, createdBy: "Демо Снабженцев",
      sentAt: null, sentTo: null, confirmedAt: null, receivedAt: null, cancelledAt: null, cancelReason: null, status: "draft", log };
    state.orders.push({ ...base, id: 31, number: ${JSON.stringify(NO_SUPPLIER_ORDER)}, supplierId: 0,
      lines: [{ id: 310, productId: 33, name: "Брус переводной деревянный, комплект", article: "БП-1/11", unit: "шт.",
        quantity: 3, received: 0, unitPrice: "8400000.00", request: "ЗВ-2026-101", lineId: 511 }] });
    state.orders.push({ ...base, id: 32, number: ${JSON.stringify(SUPPLIER_ORDER)}, supplierId: 5,
      lines: [
        { id: 320, productId: 31, name: "Перевод стрелочный Р65 марки 1/11", article: "СП-Р65-11", unit: "шт.", quantity: 2,
          received: 0, unitPrice: "90000000.00", request: "ЗВ-2026-097", lineId: 501, offer: { incoterms: "FCA", validUntil: "2099-12-31" } },
        { id: 321, productId: 32, name: "Привод стрелочный электромеханический СП-6М", article: "СП-6М", unit: "шт.", quantity: 4,
          received: 0, unitPrice: "12500000.00", request: "ЗВ-2026-097", lineId: 502 },
        { id: 322, productId: 41, name: "Скрепление рельсовое КБ-65", article: "КБ-65", unit: "компл.", quantity: 10,
          received: 0, unitPrice: "185000.00", request: null, lineId: null },
      ] });
    state.orderSeq = 32;
    window.localStorage.setItem(key, JSON.stringify(state));
  })()`);
}

for (const width of WIDTHS) {
  test(`ЗАКАЗ-3: результат — черновики с источником цены (${String(width)})`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 1300 : 982 });
    await loginAndWait(page, "supply@demo.example");

    // «Заказать недостающее» → «На дефицит» → «Создать черновик»: цены переходят из расчёта
    await spaGoto(page, "/erp/stock/new?mode=shortage&request=ЗВ-2026-097");
    await expect(page.getByRole("radio", { name: "На дефицит заявки" })).toBeChecked();
    await chooseOrAddAddressee(page, "ООО «Вымышленная Сталь»", "Партнёр");
    await page.getByRole("button", { name: "Создать черновик" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${SHORTAGE_ORDER}` }),
    ).toBeVisible();
    const lines = page.getByRole("table");
    await expect(lines.getByText("Перевод стрелочный Р65 марки 1/11")).toBeVisible();
    await expect(lines.getByText("Привод стрелочный электромеханический СП-6М")).toBeVisible();
    // цена есть у обеих строк (партнёр и расчёт), «Без цены» нет, монтаж (услуга) в заказ не попал
    await expect(page.getByText("90 000 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("12 500 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("из расчёта")).toHaveCount(1);
    await expect(page.getByText(/Цена партнёра: /)).toHaveCount(1);
    await expect(page.getByText(/Без цены/)).toHaveCount(0);
    await expect(page.getByText("Монтаж и пусконаладка")).toHaveCount(0);
    await expectNoViolations(page, "черновик «На дефицит», цены из расчёта");
    await shot(page, "result-shortage-draft", width);

    // как после принятия КП: черновик с поставщиком и черновик без поставщика
    await seedAcceptedQuoteDrafts(page);
    await page.reload();

    await spaGoto(page, "/erp/stock?view=orders");
    await expect(page.getByText("Поставщик не выбран").first()).toBeVisible();
    await expect(page.getByText(SUPPLIER_ORDER).first()).toBeVisible();
    await expect(page.getByText(SHORTAGE_ORDER).first()).toBeVisible();
    await expectNoViolations(page, "список: черновики поставщиков и «Поставщик не выбран»");
    await shot(page, "result-drafts-list", width);

    await spaGoto(page, `/erp/stock/${SUPPLIER_ORDER}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${SUPPLIER_ORDER}` }),
    ).toBeVisible();
    // три строки, ни одна не потеряна; у каждой — цена; источник: партнёр / «из расчёта» / введена в заказе
    await expect(page.getByText("Скрепление рельсовое КБ-65").first()).toBeVisible();
    await expect(page.getByText("90 000 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("12 500 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("185 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText(/Цена партнёра: /)).toHaveCount(1);
    await expect(page.getByText("из расчёта")).toHaveCount(1);
    await expect(page.getByText(/Без цены/)).toHaveCount(0);
    await expectNoViolations(page, "черновик поставщика, источники цен");
    await shot(page, "result-supplier-draft", width);

    await spaGoto(page, `/erp/stock/${NO_SUPPLIER_ORDER}`);
    await expect(page.getByText(/Поставщик не выбран: строки принятого КП/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Выбрать поставщика" })).toBeVisible();
    await expect(page.getByText("Брус переводной деревянный, комплект").first()).toBeVisible();
    await expect(page.getByText("8 400 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("из расчёта")).toHaveCount(1);
    await expect(page.getByRole("button", { name: "Отправить партнёру" })).toHaveCount(0);
    await expectNoViolations(page, "черновик без поставщика, действие выбора");
    await shot(page, "result-no-supplier-draft", width);
  });
}
