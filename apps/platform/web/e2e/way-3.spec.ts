import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// WAY-3 (WAY-OUT) на MSW, 1440 и 390 px, axe WCAG 2.1 AA: принятый товар — «пора отгружать» на заказе и в «Исполнении»,
// менеджеру — почему «Доставлено» ещё нет и кто это делает, снабженцу — строка «Отгрузить товар» в «Задачах».
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/way-3), если он задан.
const WIDTHS = [1440, 390] as const;
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-098")}`;
const ORDER = `/erp/stock/${encodeURIComponent(`ЗП-${String(new Date().getFullYear())}-028`)}`;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await waitForMotionEnd(page);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

async function open(
  page: Page,
  email: string,
  width: number,
  goods: "reserved" | "ordered" = "reserved",
): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
  await page.addInitScript((flag) => {
    window.localStorage.setItem(flag, "on");
  }, `rt-pf-mock-goods-${goods}`);
  await loginAndWait(page, email);
}

const execution = (page: Page) =>
  page.locator(".ant-card", { has: page.getByRole("heading", { name: "Исполнение" }) });

async function noSideScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

test.describe("WAY-3: пора отгружать и почему «Доставлено» ещё нет", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`снабженец: заказ после приёмки, ${String(width)} px`, async ({ page }) => {
      await open(page, "supply@demo.example", width);
      await spaGoto(page, ORDER);
      await page.getByRole("button", { name: "Принять товар" }).first().click();
      const dialog = page.getByRole("dialog");
      // серийный товар с документом соответствия: номера и сертификат — по правилам приёмки
      await dialog.getByRole("textbox", { name: /Серийные номера/ }).fill("SN-001\nSN-002");
      await dialog.getByRole("textbox", { name: /сертификата или декларации/ }).fill("СС-12/26");
      const validUntil = dialog.getByRole("textbox", { name: "Действует до" });
      await validUntil.fill(`01.06.${String(new Date().getFullYear() + 2)}`);
      await validUntil.press("Enter");
      await dialog.getByRole("button", { name: "Принять", exact: true }).click();
      const note = page.getByTestId("order-ready-to-ship");
      await expect(note).toContainText("Пора отгружать");
      await expect(note.getByRole("link", { name: "Отгрузить ПР-2026-099" })).toBeVisible();
      await expect(dialog).toHaveCount(0);
      // снимок — после повторного открытия: без тоста и с таблицей, измеренной заново
      await page.reload();
      await expect(note).toContainText("Пора отгружать");
      await noSideScroll(page);
      // таблица состава помещается в рамку и при открытой боковой панели: «Сумма» не обрезана
      await expect
        .poll(() =>
          page.evaluate<number>(
            `Math.max(0, ...Array.from(document.querySelectorAll("table.pf-dt-table")).map((t) => t.scrollWidth - t.parentElement.clientWidth))`,
          ),
        )
        .toBeLessThanOrEqual(0);
      await expectNoViolations(page, `заказ, пора отгружать ${String(width)}`);
      await shot(page, "order-ready-to-ship");
    });

    test(`снабженец: проект с товаром в резерве, ${String(width)} px`, async ({ page }) => {
      await open(page, "supply@demo.example", width);
      await spaGoto(page, PROJECT);
      const card = execution(page);
      await expect(card.getByRole("link", { name: "Отгрузить со склада" })).toBeVisible();
      await card.scrollIntoViewIfNeeded();
      await noSideScroll(page);
      await expectNoViolations(page, `проект, снабженец ${String(width)}`);
      await shot(page, "project-supply");
    });

    test(`снабженец: заказ подтверждён, товар не принят, ${String(width)} px`, async ({ page }) => {
      await open(page, "supply@demo.example", width, "ordered");
      await spaGoto(page, PROJECT);
      const card = execution(page);
      await expect(card.getByTestId("project-delivery-wait")).toContainText("ещё не принят");
      await expect(card.getByRole("link", { name: /Открыть заказ ЗП-/ })).toBeVisible();
      await card.scrollIntoViewIfNeeded();
      await noSideScroll(page);
      await expectNoViolations(page, `проект, приёмка ${String(width)}`);
      await shot(page, "project-receipt");
    });

    test(`менеджер: почему нет «Доставлено», ${String(width)} px`, async ({ page }) => {
      await open(page, "manager@demo.example", width);
      await spaGoto(page, PROJECT);
      const card = execution(page);
      await expect(card.getByTestId("project-delivery-wait")).toContainText("ждёт отгрузки");
      await expect(card.getByTestId("project-marks-by")).toContainText("Демо Складов");
      await expect(card.getByRole("button", { name: "Доставлено" })).toHaveCount(0);
      await card.scrollIntoViewIfNeeded();
      await noSideScroll(page);
      await expectNoViolations(page, `проект, менеджер ${String(width)}`);
      await shot(page, "project-manager");
    });

    test(`снабженец: строка «Отгрузить товар» в «Задачах», ${String(width)} px`, async ({
      page,
    }) => {
      await open(page, "supply@demo.example", width);
      await spaGoto(page, "/dashboard/queue");
      const row = page.getByText(/Отгрузить товар по ПР-/).first();
      await expect(row).toBeVisible();
      await row.evaluate((element) => {
        element.scrollIntoView({ block: "center" });
      });
      await noSideScroll(page);
      await expectNoViolations(page, `задачи ${String(width)}`);
      await shot(page, "queue-ship");
    });
  }
});
