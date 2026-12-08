import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// MAIL-ED2: ответ лиду по почте — тот же редактор и тот же помощник («Подготовить текст»), что у исходящего письма и ответа
// на входящее; в Telegram — простое поле. На MSW, обе ширины, axe, без горизонтальной прокрутки; снимки — в E2E_SCREENSHOT_DIR.
const WIDTHS = [1512, 390] as const;
const MESSAGES_KEY = "rt-pf-mock-messages";
const LEADS_KEY = "rt-pf-mock-crm-leads";
const MAIL_KEY = "rt-pf-mock-inbound-mail";

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(500);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

async function expectNoHorizontalScroll(page: Page, where: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - document.documentElement.clientWidth",
  );
  expect(overflow, `горизонтальная прокрутка: ${where}`).toBeLessThanOrEqual(0);
}

async function expectNoViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .exclude("iframe.pf-mail-frame")
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

async function freshSession(page: Page, email: string, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
  if (page.url().startsWith("http")) {
    await page.evaluate(
      `window.localStorage.removeItem("rt-pf-mock-session"); window.localStorage.removeItem("${MESSAGES_KEY}"); window.localStorage.removeItem("${LEADS_KEY}"); window.localStorage.removeItem("${MAIL_KEY}")`,
    );
  }
  await loginAndWait(page, email);
}

test.describe("MAIL-ED2: один редактор для письма", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("ответ лиду по почте: редактор, «Подготовить текст», отправка; в Telegram — простое поле", async ({
    page,
  }) => {
    for (const width of WIDTHS) {
      await freshSession(page, "manager@demo.example", width);
      // «Взять» — в той же карточке лида, над перепиской
      await spaGoto(page, "/crm/leads?lead=L-2081&panel=open&tab=dialog");
      await expect(page.getByRole("heading", { level: 3, name: "Дильбар Почтова" })).toBeVisible();
      await page.getByRole("button", { name: "Взять", exact: true }).click();
      await expect(page.getByText("Лид у вас. Бот молчит, пока вы в диалоге.")).toBeVisible();
      await expect(
        page.getByText("Уйдёт письмом на dilbar@example.org с почты компании"),
      ).toBeVisible();
      const editor = page.getByRole("textbox", { name: "Сообщение клиенту" });
      await expect(editor).toBeVisible();
      await expect(page.getByRole("button", { name: "Подготовить текст" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Отправить", exact: true })).toBeDisabled();
      await expectNoHorizontalScroll(page, `до набора, ${String(width)}`);
      await page.getByRole("button", { name: "Отправить", exact: true }).scrollIntoViewIfNeeded();
      await shot(page, "lead-reply-before");

      await page.getByRole("button", { name: "Подготовить текст" }).click();
      await page.getByLabel("О чём письмо").fill("Прислать прайс на задвижки");
      await page.getByRole("button", { name: "Подготовить", exact: true }).click();
      await expect(editor).toContainText("Просим прислать прайс на задвижки");
      await expect(page.getByRole("button", { name: "Отправить", exact: true })).toBeEnabled();
      await expectNoHorizontalScroll(page, `после «Подготовить текст», ${String(width)}`);
      await page.getByRole("button", { name: "Отправить", exact: true }).scrollIntoViewIfNeeded();
      await shot(page, "lead-reply-assist");
      await expectNoViolations(page, `ответ лиду ${String(width)}`);

      await page.getByRole("button", { name: "Отправить", exact: true }).click();
      await expect(page.getByText("Просим прислать прайс на задвижки.").last()).toBeVisible();
      await expectNoHorizontalScroll(page, `отправлено, ${String(width)}`);
      await shot(page, "lead-reply-sent");

      // мессенджер: простое поле, прежняя подсказка, редактора нет
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=dialog");
      await expect(page.getByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();
      await expect(page.getByLabel("Сообщение клиенту")).toBeVisible();
      await expect(page.getByRole("button", { name: "Подготовить текст" })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Подсказать ответ" })).toBeVisible();
      await expectNoHorizontalScroll(page, `Telegram, ${String(width)}`);
      await shot(page, "lead-reply-telegram");
    }
  });

  test("ответ на входящее письмо на 390: без пустой карточки, помощник на месте", async ({
    page,
  }) => {
    for (const width of WIDTHS) {
      await freshSession(page, "registrar@demo.example", width);
      await spaGoto(page, "/eds/mail/18");
      await expect(page.getByRole("textbox", { name: "Текст ответа" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Подготовить текст" })).toBeVisible();
      // журнала нет — нет и пустой карточки под ответом
      await expect(page.locator(".ant-card:not(:has(*))")).toHaveCount(0);
      await expect(page.locator(".ant-card-body:empty")).toHaveCount(0);
      await expectNoHorizontalScroll(page, `письмо, ${String(width)}`);
      await page.getByRole("button", { name: "Отправить ответ" }).scrollIntoViewIfNeeded();
      await shot(page, "mail-reply");
      await expectNoViolations(page, `письмо ${String(width)}`);
    }
  });
});
