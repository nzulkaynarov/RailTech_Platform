import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// STAND22-FIX N1: согласующий, которому шаг служебки назначен лично (раздела согласования нет), решает на экране.
// Обе ширины, axe, снимки в docs/screens/stand22fix/. Карточки импорта (N2, N3) — `class3links.spec.ts`.
const WIDTHS = [1512, 390] as const;
const ENGINEER = "engineer@demo.example";
const MEMO = "СЗ-2026/014";

async function expectFits(page: Page, where: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - window.innerWidth",
  );
  expect(overflow, where).toBeLessThanOrEqual(0);
}

test.describe("служебка: назначенный согласующий без права раздела", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`форма решения есть у адресата шага, у чужого её нет · ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, ENGINEER);
      await spaGoto(page, `/eds/approvals/${encodeURIComponent(MEMO)}`);
      await expect(page.getByText("Решение принимает согласующий.")).toBeVisible();
      await expect(page.getByRole("button", { name: "Согласовать" })).toBeHidden();
      await expectNoViolations(page, `чужая служебка ${String(width)}`);
      await settledScreenshot(page, "memo-stranger");

      await page.evaluate(
        `window.localStorage.setItem("rt-pf-mock-memo-addressee", ${JSON.stringify(MEMO)})`,
      );
      await page.reload();
      await expect(page.getByRole("button", { name: "Согласовать" })).toBeVisible();
      await expect(page.getByText("Только просмотр")).toBeHidden();
      await expectNoViolations(page, `адресат шага ${String(width)}`);
      await expectFits(page, "адресат шага");
      await settledScreenshot(page, "memo-addressee");
    });
  }
});
