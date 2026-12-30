import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIG-3: строка «Подпись» под «Отправить» в ответе лиду и на письмо и в окне «Отправка». Что уйдёт — названо и видно в
// выборе, переключение в одно нажатие запоминается за адресом. На MSW; снимки — в E2E_SCREENSHOT_DIR (docs/screens/sig-3).
const WIDTHS = [1920, 1512, 1280, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  await waitForMotionEnd(page);
  await settledScreenshot(page, name);
}

const line = (page: Page, set: string) => page.getByRole("button", { name: `Подпись: ${set}` });

async function open(page: Page, email: string, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
  await loginAndWait(page, email);
}

test.describe("SIG-3: подпись переписки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`ответ лиду письмом: выбор виден, переключается и запоминается, ${String(width)} px`, async ({
      page,
    }) => {
      await open(page, "manager@demo.example", width);
      await spaGoto(page, "/crm/leads?lead=L-2081&panel=open&tab=dialog");
      await page.getByRole("button", { name: "Взять", exact: true }).click();
      await expect(line(page, "Лицо компании")).toBeVisible();
      await line(page, "Лицо компании").scrollIntoViewIfNeeded();
      await shot(page, "lead-reply-line");

      await line(page, "Лицо компании").click();
      await expect(page.getByRole("radio", { name: /Лицо компании/ })).toBeChecked();
      await expect(page.getByText("по умолчанию")).toBeVisible();
      await expectNoViolations(page, `выбор подписи, ${String(width)}`);
      await shot(page, "lead-reply-choice");

      await page.getByRole("radio", { name: /Прямой контакт/ }).click();
      await expect(line(page, "Прямой контакт")).toBeVisible();
      // Переписку открыли заново — выбор тот же
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=dialog");
      await expect(page.getByLabel("Сообщение клиенту")).toBeVisible();
      await expect(page.getByText("Подпись:")).toHaveCount(0); // Telegram: подписи нет
      await spaGoto(page, "/crm/leads?lead=L-2081&panel=open&tab=dialog");
      await expect(line(page, "Прямой контакт")).toBeVisible();
    });

    test(`ответ на письмо: строка под «Отправить ответ», ${String(width)} px`, async ({ page }) => {
      await open(page, "registrar@demo.example", width);
      await spaGoto(page, "/eds/mail/18");
      await expect(line(page, "Прямой контакт")).toBeVisible();
      await line(page, "Прямой контакт").scrollIntoViewIfNeeded();
      await expectNoViolations(page, `ответ на письмо, ${String(width)}`);
      await shot(page, "mail-reply-line");
    });

    test(`окно «Отправка» КП: строка «Подпись», ${String(width)} px`, async ({ page }) => {
      await open(page, "director@demo.example", width);
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
      await page
        .getByRole("form", { name: "Одобрение КП" })
        .getByRole("button", { name: "Одобрить КП" })
        .click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByRole("button", { name: "Подпись: Прямой контакт" })).toBeVisible();
      await expect(dialog.getByText("в письме")).toBeVisible();
      await expectNoViolations(page, `окно «Отправка», ${String(width)}`);
      await shot(page, "outbox-quote-line");
    });
  }
});
