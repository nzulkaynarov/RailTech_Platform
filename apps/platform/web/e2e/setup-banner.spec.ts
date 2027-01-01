import { type Locator, type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { accessOf } from "./support/rbac";

// SETUP-BANNER-1: у баннера настройки одно место — над содержимым; он предлагает только шаг, который сотрудник может сделать;
// предупреждение стоит выше него. MSW; снимки — при `E2E_SCREENSHOT_DIR=docs/screens/setup-banner-1`.

const SETUP_KEY = "rt-pf-mock-setup";
const FRESH = { needsAdmin: false, code: "", fresh: true, companyCreated: false, done: {} };
const WIDTHS = [1920, 1512, 1280, 390] as const;
const UNNAMED = /Это может тот, кто ведёт настройки Платформы, — напишите ему\./;

async function freshSetup(page: Page): Promise<void> {
  const key = JSON.stringify(SETUP_KEY);
  await page.addInitScript(
    `if (!window.localStorage.getItem(${key})) window.localStorage.setItem(${key}, ${JSON.stringify(JSON.stringify(FRESH))});`,
  );
}

/**
 * Директор с «Настройками» на изменение, но без каналов, подключений и прав подписи. Администраторы остаются с полным
 * доступом — они и названы как те, кто может.
 */
async function partialAccess(page: Page): Promise<void> {
  const access: Partial<Record<string, string>> = { ...accessOf("ADMIN") };
  delete access["admin.system"];
  delete access["eds.signing.manage"];
  const role = (id: string, name: string, held: Partial<Record<string, string>>) => ({
    id,
    name,
    description: "",
    system: false,
    code: "custom",
    version: 1,
    access: held,
    restricted_fields: [],
    updated_at: "2026-10-23T06:00:00.000Z",
  });
  const roles = [
    role("1", "Администратор", accessOf("ADMIN")),
    role("2", "Настройки без подключений", access),
  ];
  await page.addInitScript(
    `window.localStorage.setItem("rt-pf-mock-roles", ${JSON.stringify(JSON.stringify(roles))})`,
  );
}

const boxOf = async (of: Locator) => {
  const box = await of.boundingBox();
  if (!box) throw new Error("no box");
  return box;
};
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

/** Один адрес отвечает позже на `ms` — после записи `late` в `sessionStorage`. */
const delayed = (target: string, ms: number) => `(() => {
  const original = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const late = window.sessionStorage.getItem("late") === "1"
      && new URL(url, location.href).pathname === ${JSON.stringify(target)};
    if (!late) return original(input, init);
    return new Promise((resolve) => setTimeout(resolve, ${String(ms)})).then(() => original(input, init)).then((response) => {
      window.sessionStorage.setItem("late-answered", "1");
      return response;
    });
  };
})();`;

interface Seen {
  banner: number[];
  strip: number[];
}

/** Каждый кадр: где стоят видимые баннер и первая строка. Новое значение — значит, видимое сдвинулось. */
const FRAMES = `(() => {
  window.__seen = { banner: [], strip: [] };
  const tick = () => {
    for (const [key, selector] of [["banner", ".pf-setup-banner"], ["strip", ".pf-tg-nudge"]]) {
      const el = document.querySelector(selector);
      if (el && getComputedStyle(el).visibility === "visible") {
        const y = Math.round(el.getBoundingClientRect().top);
        const list = window.__seen[key];
        if (list[list.length - 1] !== y) list.push(y);
      }
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
})();`;

/** Самый длинный счёт: чек-лист мока отвечает «10 из 10» с несделанным шагом. */
const TEN_OF_TEN = `(() => {
  const original = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const response = await original(input, init);
    if (new URL(url, location.href).pathname !== "/api/v1/setup/checklist" || !response.ok) return response;
    const body = await response.json();
    Object.assign(body.wizard, { done: 10, total: 10, complete: true });
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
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
      await loginAndWait(page, "director@demo.example");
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
      // может только тот, кого не называют по имени (ACCESS-HINT), но и «никто» было бы неправдой
      await expect(bot.getByTestId("who-can")).toContainText(UNNAMED);
      await expect(
        bot.getByTestId("who-can").getByRole("button", { name: "Написать" }),
      ).toBeVisible();
      await expect(bot.getByRole("link")).toHaveCount(0);
      await expect(page.getByRole("link", { name: "Подключить ERP" })).toHaveCount(0);
      await expect(page.getByText("Недоступно вашей роли")).toHaveCount(0);
      // нет и фраз, зовущих сделать чужой шаг
      await expect(page.getByText(/Подключить ERP|Сначала подключите ERP/)).toHaveCount(0);
      await settledScreenshot(page, "partial-wizard");
      await bot.scrollIntoViewIfNeeded();
      await settledScreenshot(page, "partial-wizard-steps");
      await expectNoViolations(page, "Первый запуск, неполный доступ");

      // тот же ответ на странице отказа
      await spaGoto(page, "/admin/signing");
      await expect(page.getByText(UNNAMED)).toBeVisible();
      await expect(page.getByText(/не может никто/)).toHaveCount(0);
      await settledScreenshot(page, "partial-refusal");
      await expectNoViolations(page, "Нет доступа, назвать некого");
    });
  }

  for (const width of WIDTHS) {
    test(`«Состояние» и окно шага на ${String(width)}: тот же счёт, axe 0`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await freshSetup(page);
      await loginAndWait(page, "all@demo.example");
      await spaGoto(page, "/admin");
      const readiness = page.getByRole("region", { name: "Готовность · 3 из 10" });
      await expect(readiness).toBeVisible();
      // снимок — с самим блоком «Готовность» в кадре, а не только с верхом страницы
      await readiness.evaluate((el) => {
        el.scrollIntoView({ block: "start" });
      });
      // кнопка «Продолжить настройку»: на широком экране — по центру строки заголовка, на телефоне — с отступом от края
      const bar = await boxOf(readiness.locator(".pf-set-state-bar"));
      const action = await boxOf(readiness.locator(".pf-set-state-bar > .ant-btn"));
      if (width === 390) {
        expect(action.x - bar.x).toBeGreaterThanOrEqual(16);
        expect(bar.y + bar.height - (action.y + action.height)).toBeGreaterThanOrEqual(4);
      } else {
        const above = action.y - bar.y;
        const below = bar.y + bar.height - (action.y + action.height);
        expect(Math.abs(above - below)).toBeLessThanOrEqual(1);
      }
      await settledScreenshot(page, "state");
      await expectNoViolations(page, "Состояние");
      await spaGoto(page, "/admin/setup?step=bot&panel=open");
      await expect(page.getByRole("region", { name: "Шаг 6 из 10: Telegram-бот" })).toBeVisible();
      await expect(page.locator("[data-pf-skeleton]")).toHaveCount(0);
      await settledScreenshot(page, "step-window");
      await expectNoViolations(page, "окно шага");
    });
  }

  // Строки «Задач» приходят после баннера, который уже нарисован по прошлому показу: видимое не сдвигается (замер — по кадрам)
  for (const width of [1512, 390] as const) {
    for (const late of [900, 3000] as const) {
      test(`«Задачи» на ${String(width)}: сигнал через ${String(late)} мс — ни баннер, ни строки не двигаются`, async ({
        page,
      }) => {
        await page.setViewportSize({ width, height: 900 });
        await freshSetup(page);
        await page.addInitScript(`window.localStorage.setItem("rt-pf-mock-no-first-contact", "1")`);
        await page.addInitScript({
          content: delayed("/api/v1/admin/telegram/web-lead-signal", late),
        });
        await page.addInitScript({ content: FRAMES });
        await loginAndWait(page, "all@demo.example");
        await expect(banner(page)).toBeVisible();

        await page.evaluate(`window.sessionStorage.setItem("late", "1")`);
        await page.reload();
        await page.waitForFunction(`window.sessionStorage.getItem("late-answered") === "1"`);
        await page.waitForTimeout(800);
        const seen = await page.evaluate<Seen>(`window.__seen`);
        expect(seen.banner, "y видимого баннера по кадрам").toHaveLength(1);
        const warning = page.locator(".pf-tg-nudge--warn");
        if (late === 900) {
          await expect(warning).toBeVisible();
          expect(seen.strip, "y видимой строки по кадрам").toHaveLength(1);
          expect(await bottom(warning)).toBeLessThanOrEqual(await top(banner(page)));
        } else {
          await expect(warning).toHaveCount(0);
        }
      });
    }
  }

  // Телефон: баннер — одна строка на всех трёх языках и при самом длинном счёте
  for (const language of ["ru", "en", "uz"] as const) {
    test(`390, ${language}: «10 из 10» одной строкой`, async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      await freshSetup(page);
      await page.addInitScript({ content: TEN_OF_TEN });
      await loginAndWait(page, "all@demo.example");
      // язык — тем же запросом, что и меню аватара
      await page.evaluate(
        `fetch("/api/v1/me", { method: "PATCH", headers: { "Content-Type": "application/json" }, body: ${JSON.stringify(JSON.stringify({ language }))} })`,
      );
      await page.reload();
      const own = page.locator(".pf-setup-banner");
      await expect(own).toBeVisible();
      const text = own.locator(".pf-setup-banner-title");
      const expected = { ru: "Настройка: 10 из 10", en: "Setup: 10 of 10", uz: "Sozlaş: 10 / 10" };
      await expect(text).toHaveText(expected[language]);
      const measured = await text.evaluate((el) => ({
        lines: el.getClientRects().length,
        height: el.getBoundingClientRect().height,
        line: parseFloat(getComputedStyle(el).lineHeight),
        cut: el.scrollWidth > el.clientWidth,
      }));
      expect(measured.height).toBeLessThan(measured.line * 1.5);
      expect(measured.cut).toBe(false);
      // кнопки целиком внутри строки
      const box = await own.boundingBox();
      for (const control of await own.locator("a, button").all()) {
        const inner = await control.boundingBox();
        expect((inner?.x ?? 0) + (inner?.width ?? 999)).toBeLessThanOrEqual(
          (box?.x ?? 0) + (box?.width ?? 0),
        );
      }
      expect(box?.height ?? 999).toBeLessThanOrEqual(52);
      await settledScreenshot(page, `ten-${language}`);
    });
  }
});
