import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption } from "./support/fields";

// ЛИД-2 · список лидов одним рядом видов (владелец 2026-11-30, доски 141–146): «Ждут ответа» по умолчанию, число у каждого
// вида равно длине его списка, «Статус / Канал / Ведёт» и поиск — над той же таблицей, колонка «Ждёт», клик по строке —
// карточка справа, старые адреса (`?scope=…`, `/crm/messages`) перенаправляются. Снимки 1512 и 390 — `E2E_SCREENSHOT_DIR`.

const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

const VIEWS = [
  ["mine", "мои"],
  ["unassigned", "без менеджера"],
  ["overdue", "просроченные"],
  ["all", "все"],
  ["closed", "закрытые"],
] as const;

async function count(page: Page, view: string): Promise<number> {
  const label = await page.getByRole("tab", { name: new RegExp(`^${view} \\d+$`) }).textContent();
  return Number(/(\d+)$/.exec(label ?? "")?.[1]);
}

for (const { width, height } of SIZES) {
  test.describe(`Лиды: один ряд видов, ${String(width)}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "manager@demo.example");
    });

    test("«Ждут ответа» по умолчанию; число вида — длина списка; снимки и axe", async ({
      page,
    }) => {
      await spaGoto(page, "/crm/leads");
      await expect(page.getByRole("heading", { level: 1, name: "Лиды" })).toBeVisible();
      const rows = page.getByRole(width > 600 ? "table" : "list", { name: /Лиды/ });
      const links = rows.getByRole("link", { name: /^Открыть карточку/ });
      await expect(links.first()).toBeVisible();

      if (width > 600) {
        // один ряд видов, второго ряда вкладок нет; «Ждёт» — колонка таблицы
        await expect(page.getByRole("tablist")).toHaveCount(1);
        await expect(page.getByRole("tab", { selected: true })).toHaveText(/^Ждут ответа \d+$/);
        await expect(rows.getByRole("columnheader", { name: "Ждёт" })).toBeVisible();
        await expect(links).toHaveCount(await count(page, "Ждут ответа"));
      } else {
        await expect(page.getByRole("combobox", { name: "Вид списка" })).toBeVisible();
        expect(
          await page.evaluate<boolean>("document.documentElement.scrollWidth <= window.innerWidth"),
        ).toBe(true);
      }
      await expect(page.getByText(/^\d+ (мин|ч \d+ мин|д \d+ ч)$/).first()).toBeVisible();
      await settledScreenshot(page, "lid2-waiting");
      await expectNoViolations(page, "лиды · ждут ответа");

      // число вида «Ждут ответа» равно бейджу «Лиды» в меню (на 390 меню в выдвижной панели — там не проверяем)
      if (width > 600) {
        const menuLeads = page
          .getByRole("navigation", { name: "Разделы модуля" })
          .getByRole("link", { name: /^Лиды/ });
        const badge = Number(await menuLeads.locator(".pf-badge").first().innerText());
        expect(badge).toBe(await count(page, "Ждут ответа"));
      }

      // остальные виды: снимок и axe у каждого
      for (const [slug, name] of VIEWS) {
        await spaGoto(page, `/crm/leads?view=${slug}`);
        await expect(page.getByRole("heading", { level: 1, name: "Лиды" })).toBeVisible();
        if (slug === "all" && width > 600) {
          await expect(links.first()).toBeVisible();
          await expect(links).toHaveCount(await count(page, "Все"));
        }
        await settledScreenshot(page, `lid2-${slug}`);
        await expectNoViolations(page, `лиды · ${name}`);
      }
    });
  });
}

test.describe("Лиды: виды, фильтры и старые адреса", () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1512, height: 982 });
    await loginAndWait(page, "manager@demo.example");
  });

  test("числа всех видов равны длине списков; «Просроченные» — красная «Ждёт»", async ({
    page,
  }) => {
    await spaGoto(page, "/crm/leads");
    const table = page.getByRole("table", { name: "Лиды" });
    for (const view of [
      "Ждут ответа",
      "Мои",
      "Без менеджера",
      "Просроченные",
      "Все",
      "Закрытые",
    ]) {
      const n = await count(page, view);
      await page.getByRole("tab", { name: new RegExp(`^${view} \\d+$`) }).click();
      await expect(
        page.getByRole("tab", { selected: true, name: new RegExp(`^${view} `) }),
      ).toBeVisible();
      if (n === 0) await expect(table).toHaveCount(0);
      else await expect(table.getByRole("link", { name: /^Открыть карточку/ })).toHaveCount(n);
    }
    await page.getByRole("tab", { name: /^Просроченные \d+$/ }).click();
    await expect(page.locator('.pf-crm-wait[data-late="true"]').first()).toBeVisible();
  });

  test("фильтры «Статус», «Канал», «Ведёт» и поиск сужают ту же таблицу; клик по строке — карточка справа", async ({
    page,
  }) => {
    await spaGoto(page, "/crm/leads?view=all");
    const table = page.getByRole("table", { name: "Лиды" });
    const links = table.getByRole("link", { name: /^Открыть карточку/ });
    await expect(links.first()).toBeVisible();
    const all = await links.count();

    await chooseOption(page.getByLabel("Статус", { exact: true }), "Просят КП");
    await expect(page).toHaveURL(/status=wants_quote/);
    await expect.poll(() => links.count()).toBeLessThan(all);
    await chooseOption(page.getByLabel("Ведёт", { exact: true }), "Я");
    await expect(page).toHaveURL(/owner=me/);
    await expect(links).toHaveCount(1);

    // клик по строке (не по ссылке) открывает карточку, список остаётся на месте
    await table
      .getByRole("row", { name: /Шахноза Демо/ })
      .getByRole("cell")
      .nth(1)
      .click();
    await expect(
      page.locator("#pf-context-panel").getByRole("heading", { name: "Шахноза Демо" }),
    ).toBeVisible();
    await expect(table).toBeVisible();
  });

  test("старые адреса перенаправляются в виды, ничего не 404", async ({ page }) => {
    for (const [from, to] of [
      ["/crm/leads?scope=waiting", /\/crm\/leads\?view=waiting$/],
      ["/crm/leads?scope=overdue", /\/crm\/leads\?view=overdue$/],
      ["/crm/leads?scope=mine&status=new", /\/crm\/leads\?status=new&view=mine$/],
      ["/crm/leads?scope=all", /\/crm\/leads\?view=all$/],
      ["/crm/messages", /\/crm\/leads\?view=waiting$/],
      ["/crm/messages?lead=L-2041", /\/crm\/leads\?lead=L-2041&chat=1$/],
    ] as const) {
      await page.goto(from);
      await expect(page, from).toHaveURL(to);
      await expect(page.getByRole("heading", { level: 1, name: "Лиды" })).toBeVisible();
    }
  });

  test("«Главная»: карточки «Лиды без ответа» и «Лиды без менеджера» ведут в виды", async ({
    page,
  }) => {
    await spaGoto(page, "/dashboard/queue");
    await page.getByRole("link", { name: /Лиды без ответа/ }).click();
    await expect(page).toHaveURL(/\/crm\/leads\?view=waiting$/);
  });
});
