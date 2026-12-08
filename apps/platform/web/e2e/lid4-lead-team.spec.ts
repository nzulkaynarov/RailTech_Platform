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
  await page.addInitScript(
    `window.localStorage.setItem("rt-pf-mock-zones", ${JSON.stringify(JSON.stringify([zone]))});`,
  );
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

  test("путь держателя зоны: вкладка, строка, «Передать коллеге», выбор, «Передать» — 6 кликов", async ({
    page,
  }) => {
    await holdSalesZone(page);
    // Клики считаются настоящие (isTrusted) — как их делает сотрудник; клавиатурный выбор не считается
    await page.addInitScript(
      `window.__clicks = 0; document.addEventListener("click", (e) => { if (e.isTrusted) window.__clicks += 1; }, true);`,
    );
    await loginAndWait(page, "universal@demo.example");
    await spaGoto(page, "/crm/leads");
    const clicksBefore = await page.evaluate<number>("window.__clicks");
    await page.getByRole("tab", { name: /^Команда \d+$/ }).click(); // 1
    const table = page.getByRole("table", { name: "Лиды" });
    const before = await teamCount(page);
    await table
      .getByRole("row", { name: /Шахноза Демо/ })
      .getByRole("cell")
      .nth(1)
      .click(); // 2
    const panel = page.locator("#pf-context-panel");
    await expect(panel.getByRole("heading", { name: "Шахноза Демо" })).toBeVisible();
    await panel.getByRole("button", { name: /^Передать коллеге: / }).click(); // 3
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("combobox").click(); // 4
    await page
      .locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option")
      .filter({ hasText: "Демо Новичков" })
      .click(); // 5
    await settledScreenshot(page, "lid4-reassign");
    await dialog.getByRole("button", { name: "Передать" }).click(); // 6
    // лид остаётся в «Команде» (теперь у «Демо Новичков»), число то же
    await expect(dialog).toBeHidden();
    await expect(table.getByRole("row", { name: /Шахноза Демо/ })).toContainText("Демо Новичков");
    expect(await teamCount(page)).toBe(before);
    const clicks = (await page.evaluate<number>("window.__clicks")) - clicksBefore;
    expect(clicks).toBe(6);
  });

  test("без зоны вида «Команда» нет", async ({ page }) => {
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads");
    await expect(page.getByRole("tab", { name: /^Ждут ответа \d+$/ })).toBeVisible();
    await expect(page.getByRole("tab", { name: /^Команда/ })).toHaveCount(0);
    await expectNoViolations(page, "лиды · без команды");
  });
});
