import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// LEADS-WAIT-1: «Ждёт» — один факт строки во всех видах списка; запрос с сайта — первое сообщение переписки.
// Снимки 1920, 1512, 1280 и 390 — `E2E_SCREENSHOT_DIR`.

const SIZES = [
  { width: 1920, height: 1080 },
  { width: 1512, height: 982 },
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
] as const;

/** Что показывает «Ждёт» по каждому лиду вида: имя → текст (таблица, на 390 — карточки списка). */
async function waits(page: Page, view: string, mobile: boolean): Promise<Record<string, string>> {
  await spaGoto(page, `/crm/leads?view=${view}`);
  const list = page.getByRole(mobile ? "list" : "table", { name: /Лиды/ });
  await expect(list.getByRole("link", { name: /^Открыть карточку/ }).first()).toBeVisible();
  const rows = mobile ? list.getByRole("listitem") : list.getByRole("row");
  const result: Record<string, string> = {};
  for (const row of await rows.all()) {
    const link = row.getByRole("link", { name: /^Открыть карточку/ });
    if ((await link.count()) === 0) continue;
    const wait = row.locator(".pf-crm-wait");
    result[await link.innerText()] = (await wait.count()) ? await wait.innerText() : "—";
  }
  return result;
}

for (const { width, height } of SIZES) {
  const mobile = width < 600;

  test.describe(`Лиды: «Ждёт» и запрос с сайта, ${String(width)}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "manager@demo.example");
    });

    test("одно значение в «Ждут ответа», «Без менеджера» и «Все»; снимки и axe", async ({
      page,
    }) => {
      const waiting = await waits(page, "waiting", mobile);
      await settledScreenshot(page, "waiting");
      const unassigned = await waits(page, "unassigned", mobile);
      await settledScreenshot(page, "unassigned");
      const all = await waits(page, "all", mobile);
      await settledScreenshot(page, "all");
      await expectNoViolations(page, "лиды · все, столбец «Ждёт»");

      const shared = Object.keys(unassigned).filter((name) => name in waiting);
      expect(shared.length).toBeGreaterThan(0);
      for (const name of shared) expect(unassigned[name]).toBe(waiting[name]);
      for (const [name, value] of Object.entries(waiting)) expect(all[name]).toBe(value);
    });

    test("у лида с сайта в «Переписке» — его запрос, а не «Сообщений пока нет»", async ({
      page,
    }) => {
      await spaGoto(page, "/crm/leads?view=waiting");
      const list = page.getByRole(mobile ? "list" : "table", { name: /Лиды/ });
      const row = list
        .getByRole(mobile ? "listitem" : "row")
        .filter({ hasText: "Алишер Звонков" });
      await expect(row).toContainText("Новое сообщение");
      await expect(row.locator(".pf-crm-wait")).toBeVisible();
      await settledScreenshot(page, "conversation-row");

      await spaGoto(page, "/crm/leads?view=waiting&lead=L-2080&panel=open&tab=dialog");
      await expect(page.getByText("Нужны кабели силовые, 200 шт").first()).toBeVisible();
      await expect(page.getByRole("region", { name: /Переписка/ })).toContainText("Сайт");
      await expect(page.getByText("Сообщений пока нет")).toHaveCount(0);
      await expectNoViolations(page, "переписка лида с сайта");
      await settledScreenshot(page, "conversation");
    });
  });
}
