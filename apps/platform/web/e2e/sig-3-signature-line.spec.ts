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

/** На телефоне выбор стоит с равными полями слева и справа (на широком — у кнопки, в пределах экрана). */
async function expectChooserInPlace(page: Page, width: number): Promise<void> {
  await waitForMotionEnd(page);
  const box = await page.locator(".pf-sigline-overlay").boundingBox();
  if (!box) throw new Error("выбор подписи не открыт");
  const right = width - box.x - box.width;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(right).toBeGreaterThanOrEqual(0);
  if (width === 390) {
    expect(box.x).toBeGreaterThanOrEqual(8);
    expect(Math.abs(box.x - right)).toBeLessThanOrEqual(1);
  }
}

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
      await expectChooserInPlace(page, width);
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

    test(`окно «Отправка» счёта: выбор внутри окна, чужие контакты по открытию, ${String(width)} px`, async ({
      page,
    }) => {
      await open(page, "accountant@demo.example", width);
      let reveals = 0;
      page.on("request", (request) => {
        if (request.url().endsWith("/mail-signature/reveal")) reveals += 1;
      });
      await spaGoto(page, "/eds/payments?show=to_issue");
      await page.getByRole("link", { name: "Показать счёт СЧ-2026/143 в боковом окне" }).click();
      await page
        .getByRole("form", { name: "Выставить счёт" })
        .getByRole("button", { name: "Выставить счёт" })
        .click();
      const dialog = page.getByRole("dialog", { name: "Выставить и отправить счёт клиенту?" });
      await expect(dialog.getByRole("button", { name: "Подпись: Прямой контакт" })).toBeVisible();
      expect(reveals).toBe(0);
      await dialog.getByRole("button", { name: "Подпись: Прямой контакт" }).click();
      await expect(page.getByText("timur@railtech.example", { exact: false })).toBeVisible();
      expect(reveals).toBe(1);
      await expectChooserInPlace(page, width);
      await expectNoViolations(page, `выбор в окне «Отправка», ${String(width)}`);
      await shot(page, "outbox-invoice-choice");
    });

    test(`окно «Отправка»: наборы у получателей разные, ${String(width)} px`, async ({ page }) => {
      await page.addInitScript(() => {
        window.localStorage.setItem("rt-pf-mock-outbox-two", "on");
        window.localStorage.setItem(
          "rt-pf-mock-mail-signature",
          JSON.stringify({ "madina@client.example": "company" }),
        );
      });
      await open(page, "accountant@demo.example", width);
      await spaGoto(page, "/eds/payments?show=to_issue");
      await page.getByRole("link", { name: "Показать счёт СЧ-2026/143 в боковом окне" }).click();
      await page
        .getByRole("form", { name: "Выставить счёт" })
        .getByRole("button", { name: "Выставить счёт" })
        .click();
      const dialog = page.getByRole("dialog", { name: "Выставить и отправить счёт клиенту?" });
      await expect(dialog.getByRole("button", { name: "Подпись: разные" })).toBeVisible();
      await expect(dialog.getByText("madina@client.example — Лицо компании")).toBeVisible();
      await expect(dialog.getByText("azamat@client.example — Прямой контакт")).toBeVisible();
      // приглашённому идёт уведомление без подписи: в списке наборов его нет
      await expect(dialog.getByText("igor@client.example —")).toHaveCount(0);
      await expect(dialog.getByText("в письме")).toHaveCount(0);
      await dialog.getByText("madina@client.example —").scrollIntoViewIfNeeded();
      await waitForMotionEnd(page);
      await expectNoViolations(page, `наборы разные, ${String(width)}`);
      await shot(page, "outbox-invoice-mixed");
    });
  }
});
