import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// IMP-OWN (ADR-0034): сотрудник снабжения без возможности «Импорт» открывает «Документы → Импорт» и видит свои импорты —
// только свои, без кнопки загрузки. 1512 и 390.
test.describe("Автор видит свои импорты без права на архив", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: архив открыт, строки только свои, «Импорт» (загрузка) не показана`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/eds/imports");
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      await expect(page.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ })).toBeVisible();
      await expect(page.getByRole("link", { name: /Открыть импорт IMP-\d+-0141/ })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Импорт", exact: true })).toHaveCount(0);
      await expectNoViolations(page, `архив автора ${String(width)}`);
      await settledScreenshot(page, `author-own-archive-${String(width)}`);
    });
  }
});
