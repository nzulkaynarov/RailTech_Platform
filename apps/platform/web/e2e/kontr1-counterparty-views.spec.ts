import { type Locator, type Page, expect, test } from "@playwright/test";

import { loginAndWait, railLinks, settledScreenshot, spaGoto } from "./support/app";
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

    test("путь: меню → «Контрагенты» → «Ждут решения» кликами, число у вида — строки очереди", async ({
      page,
    }) => {
      await loginAndWait(page, "director@demo.example");
      const mobile = width <= 600;
      const viewSelect = page.locator(".ant-select", {
        has: page.getByRole("combobox", { name: "Тип контрагента" }),
      });
      let clicks = 0;
      const click = async (target: Locator) => {
        await target.click();
        clicks += 1;
      };
      // Телефон: модули — в нижней панели, подменю — в шторке «Меню»; её открытие тоже нажатие
      await click(
        mobile
          ? page
              .getByRole("navigation", { name: "Модули" })
              .getByRole("link", { name: /^Контакты/ })
          : railLinks(page).filter({ hasText: "Контакты" }),
      );
      if (mobile) await click(page.getByRole("button", { name: "Меню", exact: true }));
      await click(
        page.getByRole("navigation", { name: "Разделы модуля" }).getByRole("link", {
          name: /^Контрагенты/,
        }),
      );
      await expect(page.getByRole("heading", { level: 1, name: "Контрагенты" })).toBeVisible();
      const inMenuClicks = clicks;

      // Вид «Ждут решения»: один клик по вкладке (1512) или выбор в списке (390, два нажатия)
      const viewsClicks = clicks;
      if (mobile) {
        await click(viewSelect);
        await click(page.locator(".ant-select-item-option", { hasText: /^Ждут решения \d+$/ }));
      } else {
        await click(page.getByRole("tab", { name: /^Ждут решения \d+$/ }));
      }
      await expect(page).toHaveURL(/\/crm\/clients\?view=waiting$/);
      const selected = viewSelect.locator(".ant-select-selection-item");
      if (mobile) await expect(selected).toHaveText(/^Ждут решения \d+$/);
      const total = mobile
        ? Number(/(\d+)$/.exec(await selected.innerText())?.[1])
        : await count(page, "Ждут решения");
      expect(total).toBeGreaterThan(0);
      const applications = page
        .getByRole("region", { name: "Заявки на подключение" })
        .or(
          page
            .locator("section")
            .filter({
              has: page.getByRole("heading", { level: 2, name: "Заявки на подключение" }),
            }),
        );
      const bank = page.locator("section").filter({
        has: page.getByRole("heading", { level: 2, name: "Смена реквизитов" }),
      });
      await expect(applications.first()).toBeVisible();
      await expect(bank).toBeVisible();
      // число у вида = строки обеих секций; решённые заявки («Одобрена», «Отклонена») по умолчанию не показаны
      const appRows = applications
        .first()
        .getByRole(mobile ? "listitem" : "row")
        .filter({ hasNot: page.getByRole("columnheader") });
      const bankRows = bank.getByRole("listitem");
      await expect.poll(async () => (await appRows.count()) + (await bankRows.count())).toBe(total);
      await expect(applications.first().getByText(/^(Одобрена|Отклонена)$/)).toHaveCount(0);

      // Переключение вида кликом сбрасывает очередь и возвращает таблицу; число «Все» не меняется от вида
      if (mobile) {
        await viewSelect.click();
        await page.locator(".ant-select-item-option", { hasText: /^Партнёры \d+$/ }).click();
      } else {
        await page.getByRole("tab", { name: /^Партнёры \d+$/ }).click();
      }
      await expect(page).toHaveURL(/\/crm\/clients\?view=partners$/);
      await expect(page.getByRole("searchbox")).toBeVisible();
      await settledScreenshot(page, "kontr1-switched");

      console.log(
        `КОНТР-1 ${String(width)}: меню → «Контрагенты» — ${String(inMenuClicks)} нажатия, до «Ждут решения» — ${String(clicks)} (вид: ${String(clicks - viewsClicks)})`,
      );
      expect(clicks).toBe(mobile ? 5 : 3);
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
