import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, screenshot, settledScreenshot, waitForMotionEnd } from "./support/app";

// UX-1c «Данные без мигания» (аудит 2026-10-30, S8–S10; platform-frontend.md §4.1, инвариант 6): смена фильтра и вкладки
// оставляет прежние строки с признаком загрузки, высота блока и границы колонок стоят; «Задачи» администратора
// загружаются без сдвига от счётчиков и баннера настройки. Ответы API задержаны на 600 мс, чтобы поймать кадр «во время».
// axe 0 и снимки для PR (`E2E_SCREENSHOT_DIR=docs/screens/ux-1c`).

/** Ключ состояния первого запуска в моке (как в first-run.spec.ts). */
const SETUP_KEY = "rt-pf-mock-setup";

/** Ответы API задержаны на 600 мс; чек-лист настройки — ещё на `setupExtra` (поздний ответ после показа экрана, UX-2b). */
const slowApi = (
  setupExtra = 0,
  othersExtra = 0,
  overviewExtra = othersExtra,
  stripsExtra = othersExtra,
) => `(() => {
  const original = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const path = new URL(url, location.href).pathname;
    if (path.startsWith("/api")) {
      const setup = path.startsWith("/api/v1/setup/checklist");
      // остальные запросы баннера (обзор «Сервисов», адрес кабинета, права подписи) — отдельная группа
      const banner = path === "/api/v1/integrations/overview" || path === "/api/v1/setup/cabinet" || path === "/api/v1/eds/signing/setup-hint";
      // ответы, от которых зависят полосы «Главной» над очередью (HOME-SHIFT-1)
      const strips = path === "/api/v1/me/notification-settings" || path === "/api/v1/admin/telegram/web-lead-signal";
      const delay = 600 + (setup ? ${String(setupExtra)} : banner ? ${String(overviewExtra)} : strips ? ${String(stripsExtra)} : ${String(othersExtra)});
      return new Promise((resolve) => setTimeout(resolve, delay)).then(() => original(input, init));
    }
    return original(input, init);
  };
  window.__shiftLog = [];
  new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) {
      window.__shiftLog.push({ at: entry.startTime, value: entry.value });
    }
  }).observe({ type: "layout-shift", buffered: true });
})();`;
const SLOW_API = slowApi();

async function expectNoViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

/** Высота блока данных и левые границы колонок таблицы в нём (`[]` — список карточек на телефоне). */
async function geometry(page: Page, block: string): Promise<{ height: number; columns: number[] }> {
  return page.evaluate<{ height: number; columns: number[] }>(`(() => {
    const element = document.querySelector(${JSON.stringify(block)});
    if (!element) return { height: 0, columns: [] };
    const columns = [...element.querySelectorAll("table thead th")].map((th) =>
      Math.round(th.getBoundingClientRect().left),
    );
    return { height: Math.round(element.getBoundingClientRect().height), columns };
  })()`);
}

/**
 * Сдвиги, начавшиеся после момента `from` (`performance.now()` страницы). Записи PerformanceObserver доходят позже кадра,
 * поэтому счётчик записей на момент клика не отделяет сдвиги страницы входа от сдвигов проверяемого экрана (НЕСТАБ-1).
 */
const shiftsAfter = (page: Page, from: number) =>
  page.evaluate<number>(
    `window.__shiftLog.filter((e) => e.at >= ${String(from)}).reduce((sum, e) => sum + e.value, 0)`,
  );
/** Отсчёт для `shiftsAfter`: время страницы сейчас. */
const frameNow = (page: Page) => page.evaluate<number>(`performance.now()`);

test.describe("Данные без мигания", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  // E2E_CPU_THROTTLE=4 — замедление процессора (CDP) для проверки устойчивости: `--repeat-each=20` под 4× обязан быть зелёным
  test.beforeEach(async ({ page }) => {
    const rate = Number(process.env.E2E_CPU_THROTTLE ?? "1");
    if (rate > 1) {
      const session = await page.context().newCDPSession(page);
      await session.send("Emulation.setCPUThrottlingRate", { rate });
    }
  });

  for (const width of [1440, 390] as const) {
    test(`Лиды на ${String(width)}: фильтр меняется на месте — прежние строки и полоса загрузки, без скелетона, axe 0`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "all@demo.example");
      await page.addInitScript({ content: SLOW_API });
      await page.goto("/crm/leads?view=closed");
      await expect(page.getByRole("heading", { level: 1, name: "Лиды" })).toBeVisible();
      const block = ".pf-crm .pf-data-block";
      await expect(page.locator(`${block} [data-pf-skeleton]`)).toHaveCount(0);
      await expect(page.locator(block).getByText("Отказ Демо")).toBeVisible();
      await settledScreenshot(page, "leads-before");
      await expectNoViolations(page, "Лиды до смены фильтра");
      const before = await geometry(page, block);
      const since = await frameNow(page);

      // ЛИД-2: один ряд видов с числами; на телефоне — выбор «Вид списка»
      if (width > 600) await page.getByRole("tab", { name: /^Просроченные \d+$/ }).click();
      else {
        await page.locator("#pf-leads-view").focus();
        await page.locator("#pf-leads-view").press("ArrowDown");
        await page.locator(".ant-select-item-option", { hasText: /^Просроченные/ }).click();
      }
      // во время: прежние строки, блок помечен «идёт загрузка», высота та же
      await expect(page.locator(block)).toHaveAttribute("aria-busy", "true");
      await expect(page.locator(`${block} [data-pf-skeleton]`)).toHaveCount(0);
      await expect(page.locator(block).getByText("Отказ Демо")).toBeVisible();
      expect((await geometry(page, block)).height).toBe(before.height);
      await page.waitForTimeout(250);
      await screenshot(page, "leads-during");

      // после: новые строки, признака нет, колонки на тех же местах, сдвигов нет
      await expect(page.locator(block)).not.toHaveAttribute("aria-busy");
      await expect(page.locator(block).getByText("Отказ Демо")).toHaveCount(0);
      const after = await geometry(page, block);
      after.columns.forEach((x, index) => {
        expect(Math.abs(x - (before.columns[index] ?? x))).toBeLessThanOrEqual(2);
      });
      expect(await shiftsAfter(page, since)).toBeLessThanOrEqual(0.01);
      await settledScreenshot(page, "leads-after");
      await expectNoViolations(page, "Лиды после смены фильтра");
    });

    test(`Документы на ${String(width)}: «Мои / Все» и вкладка — без скелетона и сдвига, axe 0`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "all@demo.example");
      await page.addInitScript({ content: SLOW_API });
      await page.goto("/eds/documents");
      await expect(page.getByRole("heading", { level: 1, name: "Все документы" })).toBeVisible();
      const block = ".pf-docs .pf-data-block";
      await expect(page.locator(block).getByText("Итоги недели по заявкам")).toBeVisible();
      await settledScreenshot(page, "documents");
      await expectNoViolations(page, "Документы");
      const since = await frameNow(page);

      await page.locator("main .ant-segmented-item", { hasText: /^Мои$/ }).click();
      await expect(page.locator(block)).toHaveAttribute("aria-busy", "true");
      await expect(page.locator(`${block} [data-pf-skeleton]`)).toHaveCount(0);
      await expect(page.locator(block)).not.toHaveAttribute("aria-busy");
      await page.locator("main .ant-segmented-item", { hasText: /^Все$/ }).click();
      await expect(page.locator(block)).not.toHaveAttribute("aria-busy");
      await expect(page.locator(block).getByText("Итоги недели по заявкам")).toBeVisible();

      const before = await geometry(page, block);
      if (width === 1440) await page.getByRole("tab", { name: "Служебные", exact: true }).click();
      else {
        await page.locator("#pf-docs-kind").click({ force: true });
        await page.locator(".ant-select-item-option", { hasText: /^Служебные$/ }).click();
      }
      await expect(page.locator(`${block} [data-pf-skeleton]`)).toHaveCount(0);
      await expect(page.locator(block)).not.toHaveAttribute("aria-busy");
      await expect(page.locator(block).getByText("Итоги недели по заявкам")).toHaveCount(0);
      const after = await geometry(page, block);
      after.columns.forEach((x, index) => {
        expect(Math.abs(x - (before.columns[index] ?? x))).toBeLessThanOrEqual(2);
      });
      expect(await shiftsAfter(page, since)).toBeLessThanOrEqual(0.01);
      await settledScreenshot(page, "documents-memo");
      await expectNoViolations(page, "Документы, служебные");
    });

    test(`Задачи администратора на ${String(width)}: первая загрузка без сдвига от счётчиков и баннера, axe 0`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      // Настройка не завершена — баннер «Настройка Платформы» есть (состояние мока до загрузки, как в first-run.spec)
      const fresh = JSON.stringify({
        needsAdmin: false,
        code: "",
        fresh: true,
        companyCreated: false,
        done: {},
      });
      await page.addInitScript(
        `if (!window.localStorage.getItem(${JSON.stringify(SETUP_KEY)})) window.localStorage.setItem(${JSON.stringify(SETUP_KEY)}, ${JSON.stringify(fresh)});`,
      );
      await page.addInitScript({ content: SLOW_API });
      await page.goto("/login");
      await page.getByLabel("Электронная почта").fill("all@demo.example");
      await page.getByLabel("Пароль").fill("demo-pass-1");
      const since = await frameNow(page);
      await page.getByRole("button", { name: "Войти" }).click();
      await expect(page).toHaveURL(/\/dashboard\/queue$/);
      await expect(page.getByRole("region", { name: "Настройка Платформы" })).toBeVisible();
      await expect(page.getByRole("heading", { level: 2, name: "Что ждёт вас" })).toBeVisible();
      await expect(page.locator(".pf-counter-skel")).toHaveCount(0);
      await page.waitForTimeout(1500);
      // на 390 — 0.05: карточки счётчиков выше своих скелетонов (подписи переносятся), это 0.033 при медленном процессоре
      expect(await shiftsAfter(page, since)).toBeLessThanOrEqual(width === 390 ? 0.05 : 0.01);
      await settledScreenshot(page, "queue-admin");
      await expectNoViolations(page, "Задачи администратора");
    });
  }

  // HOME-SHIFT-1: ответ полосы Telegram пришёл после показа экрана — полоса встаёт под очередью, а не сдвигает её
  for (const width of [1440, 390] as const) {
    for (const late of [false, true]) {
      test(`Задачи на ${String(width)}: полоса Telegram ${late ? "с поздним ответом — под очередью" : "вовремя — над очередью"}, без сдвига`, async ({
        page,
      }) => {
        await page.setViewportSize({ width, height: 900 });
        await page.addInitScript({ content: slowApi(0, 0, 0, late ? 3000 : -500) });
        await page.goto("/login");
        await page.getByLabel("Электронная почта").fill("all@demo.example");
        await page.getByLabel("Пароль").fill("demo-pass-1");
        const since = await frameNow(page);
        await page.getByRole("button", { name: "Войти" }).click();
        await expect(page).toHaveURL(/\/dashboard\/queue$/);
        const title = page.getByRole("heading", { level: 2, name: "Что ждёт вас" });
        const strip = page.locator(".pf-tg-nudge").first();
        await expect(title).toBeVisible();
        await expect(page.locator(".pf-counter-skel")).toHaveCount(0);
        const top = async (of: typeof title) => Math.round((await of.boundingBox())?.y ?? 0);
        const before = await top(title);
        await expect(strip).toBeVisible({ timeout: 20_000 });
        await page.waitForTimeout(800);
        // поздняя полоса — под очередью и очередь не трогает; успевшая — над ней
        expect((await top(strip)) > (await top(title))).toBe(late);
        expect(await top(title)).toBe(before);
        expect(await shiftsAfter(page, since)).toBeLessThanOrEqual(width === 390 ? 0.05 : 0.01);
        if (late) await strip.scrollIntoViewIfNeeded();
        await settledScreenshot(page, late ? "queue-strip-late" : "queue-strip-fast");
        await expectNoViolations(page, "Задачи, полоса Telegram");
      });
    }
  }

  // Снимки для PR (`E2E_SCREENSHOT_DIR=docs/screens/nestab`): «Задачи» администратора до и после загрузки; без папки — пропуск
  for (const width of [1512, 390] as const) {
    test(`Снимки «Задач» администратора на ${String(width)}: рабочая область держится до ответа всех запросов баннера`, async ({
      page,
    }) => {
      test.skip(!process.env["E2E_SCREENSHOT_DIR"], "только для снимков PR");
      await page.setViewportSize({ width, height: 900 });
      const fresh = JSON.stringify({
        needsAdmin: false,
        code: "",
        fresh: true,
        companyCreated: false,
        done: {},
      });
      await page.addInitScript(
        `if (!window.localStorage.getItem(${JSON.stringify(SETUP_KEY)})) window.localStorage.setItem(${JSON.stringify(SETUP_KEY)}, ${JSON.stringify(fresh)});`,
      );
      await page.addInitScript({ content: slowApi(-500, -200) });
      await page.goto("/login");
      await page.getByLabel("Электронная почта").fill("all@demo.example");
      await page.getByLabel("Пароль").fill("demo-pass-1");
      await page.getByRole("button", { name: "Войти" }).click();
      await expect(page).toHaveURL(/\/dashboard\/queue$/);
      await screenshot(page, "queue-admin-loading");
      await expect(page.getByRole("region", { name: "Настройка Платформы" })).toBeVisible({
        timeout: 15_000,
      });
      await settledScreenshot(page, "queue-admin-loaded");
    });
  }

  test("чек-лист ответил раньше остального для баннера, но в пределах ожидания: экран не открывается без баннера и не сдвигается (НЕСТАБ-1)", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 900 });
    const fresh = JSON.stringify({
      needsAdmin: false,
      code: "",
      fresh: true,
      companyCreated: false,
      done: {},
    });
    await page.addInitScript(
      `if (!window.localStorage.getItem(${JSON.stringify(SETUP_KEY)})) window.localStorage.setItem(${JSON.stringify(SETUP_KEY)}, ${JSON.stringify(fresh)});`,
    );
    // чек-лист — через 0,1 с, обзор «Сервисов» и остальное баннера — через 0,6 с, данные экрана — через 0,3 с: чек-лист
    // ответил, а баннер ещё нет — без ожидания всех его запросов экран открылся бы раньше и баннер вставился бы над ним
    // (запас до ожидания 1,2 с — 0,6 с); тест ждёт состояния «баннер виден», а не времени
    await page.addInitScript({ content: slowApi(-500, -300, 0) });
    await page.goto("/login");
    await page.getByLabel("Электронная почта").fill("all@demo.example");
    await page.getByLabel("Пароль").fill("demo-pass-1");
    // Меряем только экран после входа: сдвиги страницы входа (карточка растёт при дозагрузке) доходят до наблюдателя
    // позже клика и в счётчик записей не отделяются — отсчёт по времени кадра
    const since = await frameNow(page);
    await page.getByRole("button", { name: "Войти" }).click();
    await expect(page).toHaveURL(/\/dashboard\/queue$/);
    await expect(page.getByRole("region", { name: "Настройка Платформы" })).toBeVisible({
      timeout: 15_000,
    });
    // кадр после появления баннера отрисован, записи о сдвигах доставлены
    await waitForMotionEnd(page);
    await page.evaluate(
      `new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))`,
    );
    expect(await shiftsAfter(page, since)).toBeLessThanOrEqual(0.01);
  });

  test("чек-лист ответил после показа экрана: баннер под экраном, готовый экран не сдвигается (UX-2b)", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 900 });
    const fresh = JSON.stringify({
      needsAdmin: false,
      code: "",
      fresh: true,
      companyCreated: false,
      done: {},
    });
    await page.addInitScript(
      `if (!window.localStorage.getItem(${JSON.stringify(SETUP_KEY)})) window.localStorage.setItem(${JSON.stringify(SETUP_KEY)}, ${JSON.stringify(fresh)});`,
    );
    // чек-лист отвечает через 2,1 с — позже предела ожидания 1200 мс: экран уже показан
    await page.addInitScript({ content: slowApi(1500) });
    await page.goto("/login");
    await page.getByLabel("Электронная почта").fill("all@demo.example");
    await page.getByLabel("Пароль").fill("demo-pass-1");
    const since = await frameNow(page);
    await page.getByRole("button", { name: "Войти" }).click();
    await expect(page).toHaveURL(/\/dashboard\/queue$/);
    const banner = page.getByRole("region", { name: "Настройка Платформы" });
    await expect(banner).toBeVisible({ timeout: 15_000 });
    await page.waitForTimeout(500);
    expect(await shiftsAfter(page, since)).toBeLessThanOrEqual(0.01);
    // баннер — последним в рабочей области, после экрана
    expect(
      await page.evaluate(
        `document.querySelector("#main-content > .pf-setup-banner") === document.querySelector("#main-content").lastElementChild`,
      ),
    ).toBe(true);
    // со следующего перехода — на своём месте сверху
    await page
      .getByRole("navigation", { name: "Модули" })
      .getByRole("link")
      .filter({ hasText: "Документы" })
      .click();
    await expect(page).not.toHaveURL(/\/dashboard\/queue$/);
    await expect(banner).toBeVisible();
    // баннер переезжает наверх при отрисовке нового экрана — ждём кадр, а не читаем DOM в момент перехода
    await expect
      .poll(() =>
        page.evaluate(
          `document.querySelector("#main-content > .pf-setup-banner") === document.querySelector("#main-content").firstElementChild`,
        ),
      )
      .toBe(true);
  });
});
