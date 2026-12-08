import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// КОНТР-1 · «Контакты · Контрагенты» одним рядом видов (владелец 2026-11-30, доски 141–146): «Все · Клиенты · Партнёры ·
// Не работаем · Тестовые · Ждут решения», число у вида равно длине его таблицы, заявки партнёров и смена реквизитов —
// одна очередь «Ждут решения», старые адреса (`?kind=…`) перенаправляются. Снимки 1512 и 390 — `E2E_SCREENSHOT_DIR`.

const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

async function count(page: Page, view: string): Promise<number> {
  const label = await page.getByRole("tab", { name: new RegExp(`^${view} \\d+$`) }).textContent();
  return Number(/(\d+)$/.exec(label ?? "")?.[1]);
}

for (const { width, height } of SIZES) {
  test.describe(`Контрагенты: один ряд видов, ${String(width)}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.setViewportSize({ width, height });
    });

    test("«Все» по умолчанию; число вида — длина таблицы; снимки и axe", async ({ page }) => {
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/crm/clients");
      await expect(page.getByRole("heading", { level: 1, name: "Контрагенты" })).toBeVisible();
      const rows = page.getByRole(width > 600 ? "table" : "list", { name: /Клиенты/ });
      const links = rows.getByRole("link", { name: /^Открыть карточку/ });
      await expect(links.first()).toBeVisible();

      if (width > 600) {
        await expect(page.getByRole("tablist")).toHaveCount(1);
        await expect(page.getByRole("tab", { selected: true })).toHaveText(/^Все \d+$/);
        await expect(links).toHaveCount(await count(page, "Все"));
        // двух старых вкладок-очередей нет: они — один вид «Ждут решения»
        await expect(page.getByRole("tab", { name: /Заявки на подключение/ })).toHaveCount(0);
        await expect(page.getByRole("tab", { name: /Смена реквизитов/ })).toHaveCount(0);
      } else {
        await expect(page.getByRole("combobox", { name: "Тип контрагента" })).toBeVisible();
        expect(
          await page.evaluate<boolean>("document.documentElement.scrollWidth <= window.innerWidth"),
        ).toBe(true);
      }
      await settledScreenshot(page, "kontr1-all");
      await expectNoViolations(page, "контрагенты · все");

      for (const [slug, name] of [
        ["clients", "клиенты"],
        ["partners", "партнёры"],
      ] as const) {
        await spaGoto(page, `/crm/clients?view=${slug}`);
        await expect(links.first()).toBeVisible();
        if (width > 600) {
          await expect(links).toHaveCount(
            await count(page, slug === "clients" ? "Клиенты" : "Партнёры"),
          );
        }
        await settledScreenshot(page, `kontr1-${slug}`);
        await expectNoViolations(page, `контрагенты · ${name}`);
      }
    });

    test("«Ждут решения»: заявки партнёров и смена реквизитов одним экраном; старый адрес ведёт сюда", async ({
      page,
    }) => {
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/crm/clients?kind=bank_changes");
      await expect(page.getByRole("heading", { level: 1, name: "Контрагенты" })).toBeVisible();
      await expect(page).toHaveURL(/\/crm\/clients\?view=waiting$/);
      await expect(
        page.getByRole("heading", { level: 2, name: "Заявки на подключение" }),
      ).toBeVisible();
      await expect(page.getByRole("heading", { level: 2, name: "Смена реквизитов" })).toBeVisible();
      if (width > 600) {
        await expect(page.getByRole("tab", { selected: true })).toHaveText(/^Ждут решения \d+$/);
      }
      await settledScreenshot(page, "kontr1-waiting");
      await expectNoViolations(page, "контрагенты · ждут решения");
    });

    test("снабжение: только партнёры и очередь, без «Все» и «Клиенты»", async ({ page }) => {
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/crm/clients");
      await expect(page.getByRole("heading", { level: 1, name: "Контрагенты" })).toBeVisible();
      if (width > 600) {
        await expect(page.getByRole("tab", { selected: true })).toHaveText(/^Партнёры \d+$/);
        await expect(page.getByRole("tab", { name: /^Все/ })).toHaveCount(0);
        await expect(page.getByRole("tab", { name: /^Клиенты/ })).toHaveCount(0);
      }
      await expectNoViolations(page, "контрагенты · снабжение");
    });
  });
}
