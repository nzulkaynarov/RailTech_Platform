import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// IMPORT-REVIEW-FAST: прайс на 1000 строк. Окно открывается страницей (сотня строк, остальные — «Ещё N»), ход проверки и записи
// виден словами «обработано N из M», потерянная работа — «Продолжаю…», повтор строки и «нет цены» названы в самой строке,
// «договорная» видна целиком. 1440 и 390.
const BIG = "c0000000-0000-4000-8000-000000000150";

async function expectNoPageScroll(page: Page, where: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - window.innerWidth",
  );
  expect(overflow, `горизонтальная прокрутка: ${where}`).toBeLessThanOrEqual(0);
}

async function openBig(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
  await loginAndWait(page, "registrar@demo.example");
  await spaGoto(page, `/eds/imports?review=${BIG}`);
  await expect(page.getByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();
  await expect(page.getByText("Строк: 1000")).toBeVisible();
}

test.describe("IMPORT-REVIEW-FAST: прайс на 1000 строк", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 390]) {
    test(`на ${String(width)}: окно страницей, ход проверки и записи, повтор и «нет цены»`, async ({
      page,
    }) => {
      await page.evaluate("0").catch(() => undefined);
      await openBig(page, width);
      await expect(page.getByRole("button", { name: "Ещё 900" })).toBeVisible();
      await expect(page.getByTestId("price-value-note").first()).toHaveText("Цена: договорная");
      await expectNoViolations(page, `окно ${String(width)}`);
      await expectNoPageScroll(page, `окно ${String(width)}`);
      await settledScreenshot(page, "window-1000");

      // повтор строки и «нет цены» — в самой строке, после проверки
      await expect(page.locator('[data-check="warning"]').first()).toBeVisible();
      await page.getByText("повтор строки 89").first().scrollIntoViewIfNeeded();
      await settledScreenshot(page, "row-notes");
      await expect(page.getByTestId("price-report-check")).toContainText("пропустим из-за ошибок");
      await page.getByTestId("price-report-check").scrollIntoViewIfNeeded();
      await settledScreenshot(page, "check-result");
      await expectNoViolations(page, `проверка ${String(width)}`);
    });

    test(`на ${String(width)}: «обработано N из M» при проверке и записи, итог`, async ({
      page,
    }) => {
      await openBig(page, width);
      await page.evaluate("window.__rtMockDelayImportJobs?.(8)");
      const price = page.getByLabel(/^Цена, строка 2$/).first();
      await price.fill("150");
      await price.blur();
      const checking = page.getByTestId("review-checking");
      await expect(checking).toHaveText(/обработано \d+ из 1000/, { timeout: 15000 });
      await checking.scrollIntoViewIfNeeded();
      await settledScreenshot(page, "check-progress");
      await expect(page.getByTestId("price-report-check")).toBeVisible({ timeout: 60000 });

      await page.evaluate("window.__rtMockDelayImportJobs?.(4)");
      await page.getByRole("button", { name: /Создать карточки и цены$/ }).click();
      const applying = page.getByTestId("review-applying");
      await expect(applying).toHaveText(/Идёт запись… обработано \d+ из 1000/, { timeout: 15000 });
      await expect(page.getByTestId("review-checking")).toBeHidden();
      await applying.scrollIntoViewIfNeeded();
      await settledScreenshot(page, "apply-progress");
      await expect(page.getByTestId("price-report-done")).toBeVisible({ timeout: 30000 });
      await expectNoViolations(page, `итог ${String(width)}`);
      await page.getByTestId("price-report-done").scrollIntoViewIfNeeded();
      await settledScreenshot(page, "result");
      // завершённый импорт — только просмотр: полей для правки нет
      await expect(page.getByLabel(/^Цена, строка 2$/)).toHaveCount(0);
    });

    test(`на ${String(width)}: потерянная работа — «Продолжаю…»`, async ({ page }) => {
      await openBig(page, width);
      await page.evaluate("window.__rtMockDelayImportJobs?.(8)");
      await page.evaluate("window.__rtMockRestartImportJobs?.(true)");
      const price = page.getByLabel(/^Цена, строка 2$/).first();
      await price.fill("151");
      await price.blur();
      const checking = page.getByTestId("review-checking");
      await expect(checking).toHaveText("Продолжаю…", { timeout: 15000 });
      await expect(page.getByText("Не получилось выполнить")).toHaveCount(0);
      await checking.scrollIntoViewIfNeeded();
      await settledScreenshot(page, "resuming");
      await expectNoViolations(page, `продолжаю ${String(width)}`);
    });
  }
});
