import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOrAddAddressee, fillDate } from "./support/fields";

// Класс «ссылка ведёт туда, где человека ждёт отказ» (волна 31): автор без права на снабжение открывает проверку своего
// импорта, чужой — видит подпись «Проверяет …» с именем автора; пропущенные строки названы с причиной; письмо без номера показывает
// «Импорт создаётся…», а не вечное «появится через минуту». Обе ширины, axe, снимки в docs/screens/class3links/.
const WIDTHS = [1512, 390] as const;
const AWAITING = "c0000000-0000-4000-8000-000000000144";
const REGISTRAR = "registrar@demo.example";

async function expectFits(page: Page, where: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - window.innerWidth",
  );
  expect(overflow, where).toBeLessThanOrEqual(0);
}

const panelOf = (page: Page, width: number) =>
  width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");

test.describe("класс «кнопка без права»: импорт", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`автор открывает проверку, чужой видит подсказку · ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, REGISTRAR);
      await spaGoto(page, `/eds/imports?import=${AWAITING}&panel=open`);
      const own = panelOf(page, width);
      await expect(own.getByRole("link", { name: "Открыть проверку" })).toBeVisible();
      await expectNoViolations(page, `свой импорт ${String(width)}`);
      await expectFits(page, "свой импорт");
      await settledScreenshot(page, "import-own-review");

      // импорт заводил коллега: проверку открывает снабжение, а человеку сказано, кто проверяет
      await page.evaluate(
        `window.localStorage.setItem("rt-pf-mock-imports-by-colleague", "${AWAITING}")`,
      );
      await page.reload();
      const foreign = panelOf(page, width);
      await expect(foreign.getByTestId("import-review-by")).toHaveText(/^Проверяет .+\.$/);
      await expect(foreign.getByRole("link", { name: "Открыть проверку" })).toBeHidden();
      await expectNoViolations(page, `чужой импорт ${String(width)}`);
      await expectFits(page, "чужой импорт");
      await settledScreenshot(page, "import-foreign-hint");
    });

    test(`пропущенная строка названа с причиной · ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, REGISTRAR);
      await spaGoto(page, `/eds/imports?review=${AWAITING}`);
      await expect(page.getByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();
      const price = page.getByLabel("Цена, строка 2");
      await price.fill("0");
      await price.blur();
      await chooseOrAddAddressee(page, "Werk Nordlicht GmbH", "Поставщик");
      await fillDate(page.getByLabel("Цены действуют до"), "2026-12-31");
      await page.getByRole("button", { name: "Принять предложенное", exact: true }).click();
      await page.getByRole("button", { name: "Создать карточки и цены" }).click();
      const notice = page.locator(".ant-alert").filter({ hasText: "Пропущено строк: 1" });
      await expect(notice).toContainText("Строка 2: цена не больше нуля");
      await expectNoViolations(page, `пропуск ${String(width)}`);
      await expectFits(page, "пропуск");
      await settledScreenshot(page, "review-skipped-reason");
    });
  }
});

test.describe("класс «кнопка без права»: письмо без номера импорта", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`«Импорт создаётся…» вместо вечного «появится» · ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, REGISTRAR);
      await spaGoto(page, "/eds/mail/18");
      await expect(page.getByRole("region", { name: "Импорт" })).toBeVisible();
      // письмо уже передано в импорт, номера ещё нет
      await page.evaluate(`(() => {
        const key = "rt-pf-mock-inbound-mail";
        const rows = JSON.parse(window.localStorage.getItem(key) ?? "[]");
        for (const row of rows) if (row.id === 18) { row.import_id = "3f6c9b2e-41a7-4d85-9e0b-7c2a5d8f1b64"; row.import_number = null; }
        window.localStorage.setItem(key, JSON.stringify(rows));
      })()`);
      await page.reload();
      const block = page.getByRole("region", { name: "Импорт" });
      await expect(block.getByText("Импорт создаётся…")).toBeVisible();
      await expect(block.getByText(/появится через минуту/)).toBeHidden();
      await expectNoViolations(page, `письмо без номера ${String(width)}`);
      await expectFits(page, "письмо без номера");
      await settledScreenshot(page, "mail-import-creating");
    });
  }
});
