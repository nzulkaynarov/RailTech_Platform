import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ФРОНТ-1.4: пустое значение — «—», без «не указана» в каждой строке списка (ui-standard §3, §17.8). MSW.
const WIDTHS = [1440, 390] as const;

test.describe("Пустое — «—»", () => {
  for (const width of WIDTHS) {
    test(`список сотрудников на ${String(width)}: нет «не указана», axe чист`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/org?view=list");
      await expect(page.getByRole("heading", { level: 1, name: "Сотрудники" })).toBeVisible();
      await expect(
        page.getByRole("link", { name: "Открыть карточку: Демо Менеджеров" }),
      ).toBeVisible();
      await expect(page.getByText("не указана")).toHaveCount(0);
      await settledScreenshot(page, `w1empty-org-${String(width)}`);
      await expectNoViolations(page, `org ${String(width)}`);
    });
  }
});
