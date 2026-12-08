import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption } from "./support/fields";

// ЛИД-4 · «Команда»: у держателя зоны в ряду видов — лиды людей его зон с колонками «Ведёт» и «Ждёт»; из карточки лид
// сотрудника зоны передаётся другому её человеку. У сотрудника без зоны вида нет. Зона — в хранилище мока (как в CRM:
// ответственный или заместитель держит её, команда — люди зоны). Снимки 1512 и 390 — `E2E_SCREENSHOT_DIR`.

const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

/** Зона «Продажи»: держит «Демо Широков», в ней менеджер и «Демо Новичков» (хранилище мока зон). */
async function holdSalesZone(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const zone = {
      id: "1",
      code: "sales",
      name: { ru: "Продажи", uz: "Savdo", en: "Sales" },
      description: { ru: "", uz: "", en: "" },
      sections: ["crm.clients"],
      responsibleId: "u-demo-universal",
      deputyId: "u-demo-manager",
      curatorId: "u-demo-new",
      basis: "",
      valid_from: null,
      valid_to: null,
      active: true,
      updated_at: "2026-11-23T09:00:00Z",
    };
    window.localStorage.setItem("rt-pf-mock-zones", JSON.stringify([zone]));
  });
}

async function teamCount(page: Page): Promise<number> {
  const label = await page.getByRole("tab", { name: /^Команда \d+$/ }).textContent();
  return Number(/(\d+)$/.exec(label ?? "")?.[1]);
}

for (const { width, height } of SIZES) {
  test.describe(`Лиды: «Команда», ${String(width)}`, () => {
    test("число вида равно длине списка, видно, кто ведёт; снимки и axe", async ({ page }) => {
      await page.setViewportSize({ width, height });
      await holdSalesZone(page);
      await loginAndWait(page, "universal@demo.example");
      await spaGoto(page, "/crm/leads?view=team");
      await expect(page.getByRole("heading", { level: 1, name: "Лиды" })).toBeVisible();
      const rows = page.getByRole(width > 600 ? "table" : "list", { name: /Лиды/ });
      const links = rows.getByRole("link", { name: /^Открыть карточку/ });
      await expect(links.first()).toBeVisible();
      if (width > 600) {
        await expect(page.getByRole("tab", { selected: true })).toHaveText(/^Команда \d+$/);
        await expect(links).toHaveCount(await teamCount(page));
        await expect(rows.getByRole("columnheader", { name: "Ведёт" })).toBeVisible();
        await expect(rows.getByRole("columnheader", { name: "Ждёт" })).toBeVisible();
        await expect(rows.getByText("Демо Менеджеров").first()).toBeVisible();
      } else {
        await expect(page.getByRole("combobox", { name: "Вид списка" })).toBeVisible();
        expect(
          await page.evaluate<boolean>("document.documentElement.scrollWidth <= window.innerWidth"),
        ).toBe(true);
      }
      await settledScreenshot(page, "lid4-team");
      await expectNoViolations(page, "лиды · команда");
    });
  });
}

test.describe("Лиды: «Команда» и передача коллеге", () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1512, height: 982 });
  });

  test("из карточки держатель зоны передаёт лид сотрудника другому человеку зоны", async ({
    page,
  }) => {
    await holdSalesZone(page);
    await loginAndWait(page, "universal@demo.example");
    await spaGoto(page, "/crm/leads?view=team");
    const table = page.getByRole("table", { name: "Лиды" });
    const before = await teamCount(page);
    await table
      .getByRole("row", { name: /Шахноза Демо/ })
      .getByRole("cell")
      .nth(1)
      .click();
    const panel = page.locator("#pf-context-panel");
    await expect(panel.getByRole("heading", { name: "Шахноза Демо" })).toBeVisible();
    await panel.getByRole("button", { name: /^Передать коллеге: / }).click();
    const dialog = page.getByRole("dialog");
    await chooseOption(dialog.getByRole("combobox"), "Демо Новичков");
    await settledScreenshot(page, "lid4-reassign");
    await dialog.getByRole("button", { name: "Передать" }).click();
    // лид остаётся в «Команде» (теперь у «Демо Новичков»), число то же
    await expect(dialog).toBeHidden();
    await expect(table.getByRole("row", { name: /Шахноза Демо/ })).toContainText("Демо Новичков");
    expect(await teamCount(page)).toBe(before);
  });

  test("без зоны вида «Команда» нет", async ({ page }) => {
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads");
    await expect(page.getByRole("tab", { name: /^Ждут ответа \d+$/ })).toBeVisible();
    await expect(page.getByRole("tab", { name: /^Команда/ })).toHaveCount(0);
    await expectNoViolations(page, "лиды · без команды");
  });
});
