import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// Повторная заявка с сайта — входящее сообщение переписки (метка «Сайт»), лид в «Ждут ответа» с «Новое»; текст один раз, без
// дубля заметкой. axe 0, снимки 1512×982 и 390×844 (`E2E_SCREENSHOT_DIR=docs/screens/repeatmsg`).
const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
];
const TEXT = "Нужен прайс на задвижки и сроки поставки";

async function openFeed(page: Page): Promise<void> {
  await loginAndWait(page, "manager@demo.example");
  await spaGoto(page, "/crm/leads?lead=L-2081&panel=open&tab=dialog");
  await expect(page.getByRole("heading", { level: 3, name: "Дильбар Почтова" })).toBeVisible();
}

for (const size of SIZES) {
  test(`${String(size.width)}: повтор с сайта — сообщение с меткой «Сайт», один раз @mobile`, async ({
    page,
  }) => {
    await page.setViewportSize(size);
    await openFeed(page);

    const feed = page.getByRole("list").filter({ hasText: TEXT });
    await expect(feed.getByText(TEXT, { exact: true })).toHaveCount(1);
    await expect(feed.getByText("Сайт", { exact: true })).toBeVisible();
    // The text is not repeated as a "[web]" note.
    await expect(page.getByText(`[web] ${TEXT}`)).toHaveCount(0);
    await settledScreenshot(page, "feed");
    await expectNoViolations(page, `переписка ${String(size.width)}`);
  });

  test(`${String(size.width)}: строка лида в «Ждут ответа» с «Новое» @mobile`, async ({ page }) => {
    await page.setViewportSize(size);
    await loginAndWait(page, "manager@demo.example");
    // ЛИД-2: «Ждут ответа» — вид списка лидов, очереди с отдельным экраном больше нет
    await spaGoto(page, "/crm/messages");
    await expect(page).toHaveURL(/\/crm\/leads/);
    const row = page.locator("tr, li.pf-crm-item").filter({ hasText: "Дильбар Почтова" }).first();
    await expect(row).toBeVisible();
    await expect(row.getByText("Новое")).toBeVisible();
    await row.scrollIntoViewIfNeeded();
    await settledScreenshot(page, "row");
    await expectNoViolations(page, `список ${String(size.width)}`);
  });
}
