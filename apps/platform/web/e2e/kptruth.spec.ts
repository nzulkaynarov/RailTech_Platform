import { type Page, expect, test } from "@playwright/test";

import { expectNoViolations } from "./support/axe";
import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// КП-ПРАВДА на MSW: одно слово состояния КП в шапке и в реестре, причина одобрения одной строкой, ошибка маржи прямо
// в поле, формула цены под таблицей расчёта. Обе ширины, axe — 0 нарушений.
const WIDTHS = [1440, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await waitForMotionEnd(page);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

async function noHorizontalScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    "document.documentElement.scrollWidth - document.documentElement.clientWidth",
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

test.describe("КП-ПРАВДА", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`шапка и реестр говорят одно слово, ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/113")}`);
      const header = page.getByRole("heading", { level: 1, name: "КП-2026/113" });
      await expect(header).toBeVisible();
      await expect(page.getByText("Отправлено клиенту").first()).toBeVisible();
      await expect(page.getByText("Одобрено", { exact: true })).toHaveCount(0);
      await shot(page, "quote-header");
      await expectNoViolations(page, `шапка КП ${String(width)}`);

      await spaGoto(page, "/eds/documents?scope=all&kind=quote");
      await expect(page.getByText("КП-2026/112").first()).toBeVisible();
      await expect(page.getByText("Отправлено клиенту", { exact: true })).toHaveCount(1);
      await expect(page.getByText("Одобрено", { exact: true })).toHaveCount(0);
      await shot(page, "registry-outgoing");
      await noHorizontalScroll(page);
      await expectNoViolations(page, `реестр ${String(width)}`);
    });

    test(`экран одобрения: одна строка «Причина», ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
      const reason = page.getByTestId("approval-reason");
      await expect(reason).toHaveCount(1);
      await expect(reason).toContainText("Причина:");
      await shot(page, "approval-reason");
      await noHorizontalScroll(page);
      await expectNoViolations(page, `одобрение ${String(width)}`);
    });

    test(`формула цены под таблицей расчёта, ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-121")}`);
      await expect(page.getByTestId("price-rule")).toContainText(
        "Цена = себестоимость / (1 − маржа",
      );
      await page.getByTestId("price-rule").scrollIntoViewIfNeeded();
      await shot(page, "calc-formula");
      await noHorizontalScroll(page);
      await expectNoViolations(page, `формула ${String(width)}`);
    });

    test(`маржа выше 95 %: ошибка прямо в поле, ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/admin/company?tab=quote");
      const target = page.getByLabel("Целевая маржа, %");
      await target.fill("96");
      await target.blur();
      await page.getByRole("button", { name: "Сохранить условия" }).click();
      await expect(page.getByText("От 0 до 95 %")).toBeVisible();
      await shot(page, "margin-error");
      await noHorizontalScroll(page);
      await expectNoViolations(page, `поле маржи ${String(width)}`);
    });
  }
});
