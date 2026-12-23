import { type Browser, type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// UI-LAYOUT-6 · шапка карточки контрагента: действия одним рядом от левого края (на телефоне — главное и «Ещё»),
// логотип по верху названия, метка роли рядом с ИНН, одна линия под вкладками, 16 px до переключателя.
const LONG_NAME =
  "Ташкентский машиностроительный завод имени Узбекского объединения тяжёлого оборудования";
const CARDS = [
  // менеджер: роли только читает — метка рядом с ИНН
  { kind: "manager", path: "/crm/clients/3?panel=open&tab=card", who: "manager@demo.example" },
  { kind: "client", path: "/crm/clients/3?panel=open&tab=card" },
  { kind: "partner", path: "/crm/clients?partner=2&panel=open&tab=card" },
] as const;

async function pageAt(browser: Browser, width: number, who: string): Promise<Page> {
  const touch = width < 600;
  const context = await browser.newContext({
    viewport: { width, height: touch ? 844 : width === 1280 ? 800 : 982 },
    hasTouch: touch,
    isMobile: touch,
    locale: "ru-RU",
    reducedMotion: "reduce",
    ...(test.info().project.use.baseURL ? { baseURL: test.info().project.use.baseURL } : {}),
  });
  const page = await context.newPage();
  await loginAndWait(page, who);
  return page;
}

interface Head {
  nameTop: number;
  logoTop: number;
  left: number;
  buttons: { left: number; right: number; top: number; bottom: number }[];
}

async function measure(page: Page): Promise<Head> {
  return page.evaluate<Head>(`(() => {
    const box = (el) => el.getBoundingClientRect();
    const card = document.querySelector('.pf-cp');
    const row = card.querySelector(':scope > .pf-fp-actions');
    return {
      nameTop: box(card.querySelector('.pf-cp-head h3')).top,
      logoTop: box(card.querySelector('.pf-cp-logo')).top,
      left: box(card).left,
      buttons: [...row.querySelectorAll(':scope > .ant-btn')].map(box)
        .map(({ left, right, top, bottom }) => ({ left, right, top, bottom })),
    };
  })()`);
}

async function check(page: Page, width: number): Promise<void> {
  const head = await measure(page);
  expect(Math.abs(head.nameTop - head.logoTop), "логотип по верху названия").toBeLessThanOrEqual(4);
  expect(Math.abs((head.buttons[0]?.left ?? -99) - head.left), "левый край").toBeLessThanOrEqual(1);
  head.buttons.slice(1).forEach((next, index) => {
    const prev = head.buttons[index];
    if (Math.abs(next.top - prev.top) > 1) return;
    expect(next.left - prev.right, "зазор между кнопками").toBeGreaterThanOrEqual(7.5);
    expect(next.left - prev.right, "зазор между кнопками").toBeLessThanOrEqual(12.5);
  });
  if (width < 600) {
    expect(head.buttons.length).toBeLessThanOrEqual(2);
    expect(new Set(head.buttons.map((button) => Math.round(button.top))).size).toBe(1);
  }
}

test.describe("UI-LAYOUT-6 · шапка карточки контрагента", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 1280, 390] as const) {
    for (const card_ of CARDS) {
      const { kind, path } = card_;
      const who = "who" in card_ ? card_.who : "director@demo.example";
      test(`${kind} ${String(width)}: короткое и длинное название, axe 0`, async ({ browser }) => {
        const page = await pageAt(browser, width, who);
        await spaGoto(page, path);
        const card = page.locator(".pf-cp");
        await expect(card.locator(".pf-cp-head h3")).toBeVisible();
        // форма нового человека на вкладке клиента: кнопки не слипаются ни с ней, ни с подвалом листа
        if (kind !== "partner") {
          await page.getByRole("tab", { name: "Заявки и проекты" }).click();
          const add = card.getByRole("button", { name: "Добавить человека" });
          await add.scrollIntoViewIfNeeded();
          await settledScreenshot(page, `${kind}-contacts`);
          await add.click();
          await expect(add).toHaveCount(0);
          await settledScreenshot(page, `${kind}-addperson`);
          await expectNoViolations(page, `${kind} новый человек ${String(width)}`);
        }
        const overview = page.getByRole("tab", { name: "Обзор" });
        await overview.click();
        await expect(page.getByRole("heading", { name: "Люди" })).toBeVisible();
        await page.waitForLoadState("networkidle");
        await settledScreenshot(page, `${kind}-short`);
        await expectNoViolations(page, `${kind} ${String(width)}`);
        await check(page, width);

        await card.getByRole("button", { name: "Реквизиты" }).click();
        const sheet = page.getByRole("dialog", { name: "Реквизиты контрагента" });
        await sheet.getByLabel("Название", { exact: true }).fill(LONG_NAME);
        await sheet.getByRole("button", { name: "Сохранить" }).click();
        await expect(sheet).toBeHidden();
        await expect(card.locator(".pf-cp-head h3")).toHaveText(LONG_NAME);
        const edit = card.getByRole("button", { name: /^(Изменить|Добавить e-mail)/ }).first();
        if ((await edit.count()) > 0) await edit.click();
        await settledScreenshot(page, `${kind}-long`);
        await expectNoViolations(page, `${kind} длинное ${String(width)}`);
        await check(page, width);

        const toggle = card.locator(".pf-cp-people .pf-contact-right:visible").first();
        if ((await toggle.count()) > 0) {
          const above = await toggle.locator("xpath=preceding-sibling::*[1]").boundingBox();
          const own = await toggle.boundingBox();
          const gap = (own?.y ?? 0) - ((above?.y ?? 0) + (above?.height ?? 0));
          expect(gap).toBeGreaterThanOrEqual(15.5);
          expect(gap).toBeLessThanOrEqual(16.5);
        }
        if (width < 600) {
          await card.getByRole("button", { name: "Ещё" }).press("Enter");
          await expect(page.getByRole("menuitem", { name: "Отметить как тестовую" })).toBeVisible();
          await expectNoViolations(page, `${kind} «Ещё» ${String(width)}`);
          await settledScreenshot(page, `${kind}-more`);
        }
        await page.context().close();
      });
    }
  }
});
