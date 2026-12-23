import { type Browser, type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { expectFitsFrame } from "./support/layout";

// UI-LAYOUT-4 · вёрсточная часть UI-STANDARD: панель лида, карточки клиента и письма, таблицы настроек, склад, заказы
// партнёрам, расчёт, счета. Телефон — с касанием (кнопки 44 px). Снимки и axe — `E2E_SCREENSHOT_DIR=docs/screens/ui-layout-4/after`.

interface Screen {
  name: string;
  path: string;
  who?: string;
}

const SCREENS: readonly Screen[] = [
  { name: "lead-dialog", path: "/crm/leads?lead=L-2050&panel=open&tab=dialog" },
  { name: "lead-about", path: "/crm/leads?lead=L-2041&panel=open&tab=lead" },
  { name: "client-card", path: "/crm/clients?partner=2&panel=open&tab=card" },
  { name: "mail-card", path: "/eds/mail/18", who: "registrar@demo.example" },
  { name: "zones", path: "/admin/zones" },
  { name: "templates", path: "/admin/templates" },
  { name: "contract-templates", path: "/eds/contract-templates" },
  {
    name: "shipments",
    path: "/erp/stock?view=shipments&request=%D0%9F%D0%A0-2026-099",
  },
  { name: "receipts", path: "/erp/stock?view=receipts" },
  { name: "supplier-orders", path: "/erp/stock?view=orders" },
  { name: "calc", path: "/erp/requests/%D0%97%D0%92-2026-101" },
  { name: "invoices", path: "/eds/payments", who: "accountant@demo.example" },
];

const DIRECTOR = "director@demo.example";

async function phone(browser: Browser, who: string): Promise<Page> {
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    hasTouch: true,
    isMobile: true,
    locale: "ru-RU",
    reducedMotion: "reduce",
    ...(test.info().project.use.baseURL ? { baseURL: test.info().project.use.baseURL } : {}),
  });
  const page = await context.newPage();
  await loginAndWait(page, who);
  return page;
}

async function open(page: Page, path: string): Promise<void> {
  await spaGoto(page, "/dashboard/queue");
  await expect(page).toHaveURL(/\/dashboard\/queue$/);
  await spaGoto(page, path);
  await page.waitForLoadState("networkidle");
  await expect(page.locator("main h1, [role=dialog] h3").first()).toBeVisible();
}

test.describe("UI-LAYOUT-4 · вёрстка", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("телефон с касанием: ничего не уходит за край, axe 0", async ({ browser }) => {
    test.setTimeout(240_000);
    const pages = new Map<string, Page>();
    for (const screen of SCREENS) {
      const who = screen.who ?? DIRECTOR;
      const page = pages.get(who) ?? (await phone(browser, who));
      pages.set(who, page);
      await open(page, screen.path);
      // шире экрана: ни страница, ни лист, ни таблица внутри своей полосы прокрутки
      const over = await page.evaluate<string[]>(`(() => {
        const found = [];
        const root = document.documentElement;
        if (root.scrollWidth > root.clientWidth + 1) found.push("page");
        for (const el of document.querySelectorAll(".pf-fp-scroll, .ant-drawer-body"))
          if (el.offsetParent !== null && el.scrollWidth > el.clientWidth + 1) found.push(el.className);
        return found;
      })()`);
      expect(over, screen.name).toEqual([]);
      await expectNoViolations(page, `${screen.name} 390`);
      await settledScreenshot(page, screen.name);
    }
    for (const page of pages.values()) await page.context().close();
  });

  test("1512 и 1280: таблицы в рамке, axe 0", async ({ browser }) => {
    test.setTimeout(240_000);
    const pages = new Map<string, Page>();
    for (const screen of SCREENS) {
      const who = screen.who ?? DIRECTOR;
      let page = pages.get(who);
      if (!page) {
        const context = await browser.newContext({
          viewport: { width: 1440, height: 900 },
          locale: "ru-RU",
          reducedMotion: "reduce",
          ...(test.info().project.use.baseURL ? { baseURL: test.info().project.use.baseURL } : {}),
        });
        page = await context.newPage();
        await loginAndWait(page, who);
        pages.set(who, page);
      }
      await open(page, screen.path);
      await expectFitsFrame(page, screen.name);
      for (const width of [1512, 1280]) {
        await page.setViewportSize({ width, height: 982 });
        await expectNoViolations(page, `${screen.name} ${String(width)}`);
        await settledScreenshot(page, screen.name);
      }
    }
    for (const page of pages.values()) await page.context().close();
  });

  test("телефон: действия лида по две одной ширины, у заказа партнёру есть сумма", async ({
    browser,
  }) => {
    const page = await phone(browser, DIRECTOR);
    await open(page, "/crm/leads?lead=L-2041&panel=open&tab=lead");
    const bar = page.getByTestId("lead-actions");
    await expect(bar.getByRole("button", { name: "Взять" })).toBeVisible();
    const widths = await page.evaluate<number[]>(`
      [...document.querySelectorAll('[data-testid="lead-actions"] .pf-fp-row > .ant-btn')]
        .map((el) => Math.round(el.getBoundingClientRect().width))
    `);
    expect(new Set(widths).size, `ширины ${widths.join(", ")}`).toBeLessThanOrEqual(2);

    await open(page, "/erp/stock?view=orders");
    const card = page
      .getByRole("list", { name: /Заказы/ })
      .getByRole("listitem")
      .first();
    await expect(card.getByText("Сумма", { exact: true })).toBeVisible();
    await expect(card.getByText("Ожидаемая дата", { exact: true })).toBeVisible();
    await page.context().close();
  });
});
