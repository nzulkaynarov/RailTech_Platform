import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// MAIL-COMPANY на MSW: лид из письма пришёл с организацией из подписи («Компания» в карточке). В заявке она стоит в поле
// серым и открывает поиск по названию; компания не выбрана, пока человек не выберет строку или не заведёт её.
// Снимки 1512 и 390 с axe (`E2E_SCREENSHOT_DIR=docs/screens/mailcompany`).
const dir = process.env["E2E_SCREENSHOT_DIR"];
const FROM_LETTER = "ООО «Ромашка Трейд»";

for (const width of [1512, 390] as const) {
  test(
    `заявка из письма: организация из письма в поле «Компания», ${String(width)}`,
    { tag: "@mobile" },
    async ({ page }) => {
      test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/leads?lead=L-2060&create=1&panel=open&tab=card");
      const form = page.getByRole("form", { name: "Создать заявку" });
      const field = page.getByLabel("Название компании", { exact: true });
      await expect(form.locator(".ant-select-selection-placeholder")).toHaveText(FROM_LETTER);
      await expect(form.locator(".ant-select-selection-item")).toHaveCount(0);
      await field.click();
      await expect(
        page.locator(".ant-select-item-option").getByText(`Завести «${FROM_LETTER}»`),
      ).toBeVisible();
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/company-from-letter-${String(width)}.png` });
      await expectNoViolations(page, `компания из письма ${String(width)}`);
    },
  );
}
