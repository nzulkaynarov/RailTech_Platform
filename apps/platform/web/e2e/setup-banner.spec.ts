import { type Locator, type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { accessOf } from "./support/rbac";

// SETUP-BANNER-1: у баннера настройки одно место — над содержимым; он предлагает только шаг, который сотрудник может сделать;
// предупреждение стоит выше него. MSW; снимки — при `E2E_SCREENSHOT_DIR=docs/screens/setup-banner-1`.

const SETUP_KEY = "rt-pf-mock-setup";
const FRESH = { needsAdmin: false, code: "", fresh: true, companyCreated: false, done: {} };
const WIDTHS = [1920, 1512, 1280, 390] as const;

async function freshSetup(page: Page): Promise<void> {
  const key = JSON.stringify(SETUP_KEY);
  await page.addInitScript(
    `if (!window.localStorage.getItem(${key})) window.localStorage.setItem(${key}, ${JSON.stringify(JSON.stringify(FRESH))});`,
  );
}

/** Сотрудник с «Настройками», но без каналов, подключений и прав подписи. */
async function partialAccess(page: Page): Promise<void> {
  const access: Partial<Record<string, string>> = { ...accessOf("ADMIN") };
  delete access["admin.system"];
  delete access["eds.signing.manage"];
  const roles = [
    {
      id: "1",
      name: "Настройки без подключений",
      description: "",
      system: false,
      code: "custom",
      version: 1,
      access,
      restricted_fields: [],
      updated_at: "2026-10-23T06:00:00.000Z",
    },
  ];
  await page.addInitScript(
    `window.localStorage.setItem("rt-pf-mock-roles", ${JSON.stringify(JSON.stringify(roles))})`,
  );
}

const banner = (page: Page) => page.getByRole("region", { name: "Настройка Платформы" });
const title = (page: Page) => page.getByRole("heading", { level: 1 }).first();
const top = async (of: Locator) => Math.round((await of.boundingBox())?.y ?? -1);
const bottom = async (of: Locator) => {
  const box = await of.boundingBox();
  return box ? Math.round(box.y + box.height) : -1;
};

/** Чек-лист отвечает на 3 с позже: видно, что место решено до ответа. Включается записью в `sessionStorage`. */
const LATE_CHECKLIST = `(() => {
  const original = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const late = window.sessionStorage.getItem("late-checklist") === "1"
      && new URL(url, location.href).pathname === "/api/v1/setup/checklist";
    if (!late) return original(input, init);
    return new Promise((resolve) => setTimeout(resolve, 3000)).then(() => original(input, init)).then((response) => {
      window.sessionStorage.setItem("late-answered", "1");
      return response;
    });
  };
})();`;

const SCREENS = [
  { name: "list", path: "/admin/org" },
  { name: "card", path: "/admin/org/u-demo-accountant" },
  { name: "settings", path: "/admin/company" },
] as const;

test.describe("Баннер настройки: одно место над содержимым", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390] as const) {
    for (const screen of SCREENS) {
      test(`${screen.name} на ${String(width)}: баннер над заголовком, заголовок не сдвигается`, async ({
        page,
      }) => {
        await page.setViewportSize({ width, height: 900 });
        await freshSetup(page);
        await page.addInitScript({ content: LATE_CHECKLIST });
        await loginAndWait(page, "all@demo.example");
        await spaGoto(page, screen.path);
        await expect(banner(page)).toBeVisible();

        // новая загрузка того же адреса с медленным чек-листом: баннер — по прошлому показу
        await page.evaluate(`window.sessionStorage.setItem("late-checklist", "1")`);
        await page.reload();
        await expect(banner(page)).toBeVisible();
        await expect(title(page)).toBeVisible();
        await expect(page.locator("[data-pf-skeleton]")).toHaveCount(0);
        expect(await page.evaluate(`window.sessionStorage.getItem("late-answered")`)).toBeNull();
        const before = await top(title(page));
        expect(await bottom(banner(page))).toBeLessThanOrEqual(before);
        await page.waitForFunction(`window.sessionStorage.getItem("late-answered") === "1"`);
        await page.waitForTimeout(500);
        expect(await top(title(page))).toBe(before);
        expect(await bottom(banner(page))).toBeLessThanOrEqual(before);
        // на телефоне — одна строка, заголовок страницы на первом экране
        if (width === 390) {
          expect((await banner(page).boundingBox())?.height ?? 999).toBeLessThanOrEqual(64);
          expect(before).toBeLessThan(450);
          // счёт виден целиком, а не обрезан многоточием
          expect(
            await banner(page)
              .locator(".pf-setup-banner-title")
              .evaluate((el) => el.scrollWidth <= el.clientWidth),
          ).toBe(true);
        }
        await settledScreenshot(page, `admin-${screen.name}`);
      });
    }

    test(`первый показ без прошлого на ${String(width)}: поздний ответ ничего не вставляет`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      await freshSetup(page);
      await page.addInitScript({ content: LATE_CHECKLIST });
      await page.addInitScript(`window.sessionStorage.setItem("late-checklist", "1")`);
      await loginAndWait(page, "all@demo.example");
      const before = await top(title(page));
      await page.waitForFunction(`window.sessionStorage.getItem("late-answered") === "1"`);
      await page.waitForTimeout(500);
      await expect(banner(page)).toHaveCount(0);
      expect(await top(title(page))).toBe(before);
      await spaGoto(page, "/admin/org");
      await expect(banner(page)).toBeVisible();
      expect(await bottom(banner(page))).toBeLessThanOrEqual(await top(title(page)));
    });
  }

  for (const width of WIDTHS) {
    test(`предупреждение выше баннера настройки на ${String(width)}, axe 0`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await freshSetup(page);
      // запрос с сайта некому принять: жёлтая строка на «Задачах»
      await page.addInitScript(`window.localStorage.setItem("rt-pf-mock-no-first-contact", "1")`);
      await loginAndWait(page, "all@demo.example");
      const warning = page.locator(".pf-tg-nudge--warn").first();
      await expect(warning).toBeVisible();
      await expect(banner(page)).toBeVisible();
      expect(await bottom(warning)).toBeLessThanOrEqual(await top(banner(page)));
      expect(await bottom(banner(page))).toBeLessThanOrEqual(await top(title(page)));
      await settledScreenshot(page, "admin-queue");
      await expectNoViolations(page, "Задачи администратора");
    });

    test(`неполный доступ на ${String(width)}: только свой шаг, чужие без кнопок, axe 0`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      await freshSetup(page);
      await partialAccess(page);
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/org");
      await expect(banner(page)).toBeVisible();
      await expect(banner(page).getByRole("link")).toHaveAttribute(
        "href",
        "/admin/setup?step=first_employee&panel=open",
      );
      await settledScreenshot(page, "partial-banner");

      await spaGoto(page, "/admin/setup?step=bot&panel=open");
      const list = page.getByRole("list", { name: "Шаги настройки" });
      const bot = list.locator('[data-step="bot"]');
      await expect(bot.getByTestId("who-can")).toBeVisible();
      await expect(bot.getByRole("link")).toHaveCount(0);
      await expect(page.getByRole("link", { name: "Подключить ERP" })).toHaveCount(0);
      await expect(page.getByText("Недоступно вашей роли")).toHaveCount(0);
      // нет и фраз, зовущих сделать чужой шаг
      await expect(page.getByText(/Подключить ERP|Сначала подключите ERP/)).toHaveCount(0);
      await settledScreenshot(page, "partial-wizard");
      await bot.scrollIntoViewIfNeeded();
      await settledScreenshot(page, "partial-wizard-steps");
      await expectNoViolations(page, "Первый запуск, неполный доступ");
    });
  }
});
