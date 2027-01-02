import { expect, test, type Page } from "@playwright/test";

import { loginAndWait } from "./support/app";
import { expectNoViolations } from "./support/axe";

// PROMISES-1 на MSW: помощь говорит только то, что уже работает, и называет возможность, а не должность; вложенные списки
// остаются списками; прежний адрес макета «Чаты» ведёт к переписке. `E2E_SCREENSHOT_DIR` — снимки.
const dir = process.env["E2E_SCREENSHOT_DIR"];

async function check(page: Page, name: string, width: number) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await expectNoViolations(page, `${name} ${String(width)}`);
  if (dir) await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

for (const width of [1920, 1512, 1280, 390]) {
  test.describe(`PROMISES-1 ${String(width)}`, () => {
    test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

    test.beforeEach(async ({ page }, info) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      // переписка открыта тому, кто работает с лидами; статьи настроек читает тот, кто их ведёт
      const who = info.title.startsWith("старый адрес") ? "manager" : "admin";
      await loginAndWait(page, `${who}@demo.example`);
    });

    test("старый адрес «Чатов» ведёт к диалогам, где клиент ждёт ответа", async ({ page }) => {
      await page.goto("/chats");
      await expect(page).toHaveURL(/\/crm\/leads\?view=waiting$/);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await check(page, "chats-redirect", width);
    });

    test("«С чего начать»", async ({ page }) => {
      await page.goto("/help");
      await expect(page.getByRole("heading", { level: 1, name: "Помощь" })).toBeVisible();
      await expect(page.getByText("Что ожидается")).toHaveCount(0);
      await check(page, "help-start", width);
    });

    test("статья называет возможности, вложенный список — список", async ({ page }) => {
      await page.goto("/help/articles/admin-spend");
      const nested = page.locator(".pf-md li li").first();
      await expect(nested).toBeVisible();
      // страница прокручивается внутри рамки: без этого на телефоне список остаётся ниже снимка
      await nested.evaluate((item) => {
        item.scrollIntoView({ block: "center" });
      });
      await check(page, "article-nested", width);
    });

    test("переписанная статья «С чего начать»", async ({ page }) => {
      await page.goto("/help/articles/getting-started");
      await expect(page.getByRole("heading", { name: "Регистрация писем и разбор" })).toBeVisible();
      await check(page, "article-start", width);
    });

    test("окно обращения обещает Telegram только привязавшему", async ({ page }) => {
      await page.goto("/help");
      await page.getByRole("button", { name: "Написать администратору" }).first().click();
      const dialog = page.getByRole("dialog", { name: "Написать администратору" });
      await expect(dialog.getByText(/Ответ придёт в Платформе/)).toBeVisible();
      await check(page, "write", width);
    });

    test("в окне помощи нет вкладки «Что ожидается»", async ({ page }) => {
      await page.getByRole("button", { name: "Помощь (клавиша ?)" }).click();
      const drawer = page.getByRole("dialog", { name: "Помощь" });
      await expect(drawer.getByRole("link", { name: "Все статьи" })).toBeVisible();
      await expect(drawer.getByText("Что ожидается")).toHaveCount(0);
    });
  });
}
