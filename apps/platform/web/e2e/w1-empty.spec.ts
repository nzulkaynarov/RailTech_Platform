import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ФРОНТ-1.4: пустое значение — «—», без «не указана» в каждой строке списка (ui-standard §3, §17.8). MSW.
const WIDTHS = [1512, 390] as const;

test.describe("Пустое — «—»", () => {
  for (const width of WIDTHS) {
    test(`список сотрудников на ${String(width)}: нет «не указана», axe чист`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/org?view=list");
      await expect(page.getByRole("heading", { level: 1, name: "Сотрудники" })).toBeVisible();
      await expect(
        page.getByRole("link", { name: "Открыть карточку: Демо Менеджеров" }),
      ).toBeVisible();
      await expect(page.getByText("не указана")).toHaveCount(0);
      await expect(page.getByText("Нет ролей")).toHaveCount(0);
      await settledScreenshot(page, "org");
      await expectNoViolations(page, `org ${String(width)}`);
    });
  }
});

// «Сегодня», а не «через 0 дн.»: полномочие подписи с последним днём сегодня — в «Состоянии» и в «Правах подписи».
test.describe("Срок «сегодня»", () => {
  for (const width of WIDTHS) {
    test(`«Состояние» на ${String(width)}: «истекает сегодня», axe чист`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      // мок «Прав подписи»: добавляет полномочие, последний день которого — сегодня
      await page.addInitScript("window.__rtMockSigningToday = true;");
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin");
      await expect(page.getByRole("heading", { level: 1, name: "Состояние" })).toBeVisible();
      await expect(page.getByText("Полномочие подписи истекает сегодня")).toBeVisible();
      await expect(page.getByText(/через 0\sдн/)).toHaveCount(0);
      await settledScreenshot(page, "state");
      await expectNoViolations(page, `state ${String(width)}`);
    });
  }
});

// Расчёт: выбор цены партнёра без срока — «Демо Металл · 7 900 $», без «до без срока»; срок поставки без данных — «—».
test.describe("Расчёт: цена партнёра без срока", () => {
  for (const width of WIDTHS) {
    test(`выбор цены на ${String(width)}: нет «до без срока», axe чист`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}`);
      await expect(
        page.getByRole("heading", { level: 1, name: "Расчёт по заявке ЗВ-2026-097" }),
      ).toBeVisible();
      await page.getByTestId("partner-source").first().getByRole("button").click();
      const option = page.getByRole("option", { name: /ООО «Демо Металл» · / });
      await expect(option).toBeVisible();
      await expect(page.getByText(/до без срока|until no end date/)).toHaveCount(0);
      await expect(option).not.toContainText(" до ");
      await page.getByTestId("partner-source").first().scrollIntoViewIfNeeded();
      await settledScreenshot(page, "partner-option");
      await expectNoViolations(page, `выбор цены партнёра ${String(width)}`);
    });
  }
});

// Состав КП: у услуги нет срока поставки — «—» (на телефоне строки нет), а не «0 дн.».
test.describe("Состав КП: срок", () => {
  for (const width of WIDTHS) {
    test(`карточка КП на ${String(width)}: срок услуги «—», нет «0 дн.», axe чист`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
      await expect(page.getByRole("heading", { level: 1, name: "КП-2026/115" })).toBeVisible();
      await expect(page.getByText("Шефмонтаж и наладка").first()).toBeVisible();
      await expect(page.getByText(/0\sдн/)).toHaveCount(0);
      await page.getByText("Шефмонтаж и наладка").first().scrollIntoViewIfNeeded();
      // «Срок» ищется по подписи: столбец, свёрнутая под название пара (1512, открыта боковая панель) или карточка (390)
      const card = width === 390;
      const service = page
        .getByRole(card ? "listitem" : "row")
        .filter({ hasText: "Шефмонтаж и наладка" })
        .first();
      const headers = await page.getByRole("columnheader").allTextContents();
      const term =
        headers.indexOf("Срок") >= 0
          ? service.getByRole("cell").nth(headers.indexOf("Срок"))
          : service.locator('dt:text-is("Срок") + dd, [data-fold="term"] > div');
      await expect(term).toHaveText("—");
      if (card) {
        // в карточке на телефоне строка без значения не показывается (UI-LAYOUT-4)
        await expect(term).toBeHidden();
      } else {
        await term.scrollIntoViewIfNeeded();
        await expect(term).toBeInViewport();
      }
      await settledScreenshot(page, "quote-term");
      await expectNoViolations(page, `состав КП ${String(width)}`);
    });
  }
});
