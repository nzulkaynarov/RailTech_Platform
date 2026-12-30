import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// OUT-A2 (DECISIONS 2026-12-16): остаток — отметки Кабинета по договору и приёмке, письмо партнёру о публикации карточки и
// уведомление в группу мессенджера называются до нажатия. Описание приходит с сервера (моки повторяют ответ ERP и BFF).
const WIDTHS = [1920, 1512, 1280, 390] as const;

const project = (n: string) => `/eds/projects/${encodeURIComponent(`ПР-2026-${n}`)}`;

async function open(page: Page, width: number, login: string, path: string): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
  await loginAndWait(page, login);
  await spaGoto(page, path);
}

/** Строка названа, видна и не выходит за экран; страница не ползёт вбок. */
async function shows(page: Page, text: string | RegExp, name: string): Promise<void> {
  const line = page.getByTestId("client-receives").filter({ hasText: text }).first();
  await line.scrollIntoViewIfNeeded();
  await expect(line).toBeVisible();
  const over = await page.evaluate<number>(
    "document.documentElement.scrollWidth - document.documentElement.clientWidth",
  );
  expect(over).toBeLessThanOrEqual(0);
  await settledScreenshot(page, name);
  await expectNoViolations(page, name);
}

for (const width of WIDTHS) {
  test.describe(`до нажатия видно, что уйдёт (${String(width)})`, () => {
    test("согласие клиента и подписанный оригинал", async ({ page }) => {
      await page.addInitScript(() => {
        window.localStorage.setItem("rt-pf-mock-signed-by-us", "on");
      });
      await open(page, width, "director@demo.example", project("105"));
      await shows(page, "ждёт вашей подписи", "client-agreed");
      await page.getByRole("button", { name: "Внести подписанный оригинал" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByTestId("client-receives")).toContainText(
        "подписан обеими сторонами",
      );
      await shows(page, "подписан обеими сторонами", "signed-original");
    });

    test("отправка на подпись", async ({ page }) => {
      await page.addInitScript(() => {
        window.localStorage.setItem("rt-pf-mock-contract-needed", "on");
      });
      await open(page, width, "director@demo.example", project("098"));
      await shows(page, /После нашей подписи клиенту уйдёт/, "request-signing");
    });

    test("публикация карточки партнёра", async ({ page }) => {
      await open(page, width, "supply@demo.example", "/erp/catalog?review=waiting&item=7");
      await shows(page, /Партнёру уйдёт: «Карточка «Шайба/, "publish-card");
    });

    test("приёмка заказа поставщику", async ({ page }) => {
      await open(page, width, "supply@demo.example", "/erp/stock?view=orders");
      await spaGoto(page, `/erp/stock/${encodeURIComponent("ЗП-2026-028")}`);
      await page.getByRole("button", { name: "Принять товар" }).click();
      await shows(page, /Партнёру уйдёт: «Склад принял поставку/, "receive-goods");
    });

    test("подключение группы", async ({ page }) => {
      await open(page, width, "all@demo.example", "/admin/telegram?tab=groups");
      await shows(page, /В группу уйдёт: «Сообщения и файлы/, "telegram-group");
    });
  });
}
