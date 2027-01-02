import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// GATES-KNOWN-1: человеку с одним личным правом пункт меню, ведущий в отказ, не показан, а по адресу открывается общий
// «Нет доступа». Уровни читающего задаёт мок (`rt-pf-mock-limits`); «Задачи» есть у каждого сотрудника.
const WIDTHS = [1512, 1280, 390, 1920] as const;
const MENU = 'nav[data-tour="menu"]';
// держатели возможности, а если назвать некого — те, кто её выдаёт
const WHO = /(Это могут|Назначить может|Её выдают): /;

interface Case {
  name: string;
  resources: Record<string, "read" | "full">;
  path: string;
  /** Чего не хватает: название в отказе и называется ли «кто может» */
  title: string | RegExp;
  who: boolean;
}

const QUEUE = { "dashboard.queue": "full" } as const;

const CASES: readonly Case[] = [
  {
    name: "imports-stock-read",
    resources: { ...QUEUE, "erp.stock": "read" },
    path: "/eds/imports",
    title: /«.+»/,
    who: true,
  },
  {
    name: "documents-register-only",
    resources: { ...QUEUE, "eds.inbox.register": "full" },
    path: "/eds/documents",
    title: /«.+»/,
    who: true,
  },
  {
    name: "web-forms-system-only",
    resources: { ...QUEUE, "admin.system": "full" },
    path: "/admin/web-forms",
    title: /«.+»/,
    who: true,
  },
  {
    // «Задачи» выдачей не правятся, поэтому такого человека в каталоге нет: экран отвечает общими словами
    name: "summary-without-queue",
    resources: { "dashboard.summary": "read" },
    path: "/dashboard/summary",
    title: "Этот раздел вам не открыт",
    who: false,
  },
];

async function asReader(page: Page, resources: Case["resources"]): Promise<void> {
  await page.addInitScript(
    (value: string) => {
      window.localStorage.setItem("rt-pf-mock-limits", value);
    },
    JSON.stringify({ readerResources: resources }),
  );
  await loginAndWait(page, "manager@demo.example");
  // вход кладёт профиль из ответа сессии: уровни читающего приходят с `GET /me` при следующем открытии
  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
}

test.describe("пункт меню не ведёт в отказ", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    for (const one of CASES) {
      test(`${one.name}, ${String(width)} px`, async ({ page }) => {
        await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
        await asReader(page, one.resources);
        await spaGoto(page, one.path);
        await expect(page.getByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
        await expect(page.getByRole("heading", { level: 2, name: one.title })).toBeVisible();
        await expect(page.getByText(WHO)).toHaveCount(one.who ? 1 : 0);
        // на телефоне подменю скрыто в листе: пункта нет и в разметке
        await expect(page.locator(`${MENU} a[href^="${one.path}"]`)).toHaveCount(0);
        await expectNoViolations(page, `${one.name} ${String(width)}`);
        await settledScreenshot(page, `${one.name}-${String(width)}`);
      });
    }
  }
});
