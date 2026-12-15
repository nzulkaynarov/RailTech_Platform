import { type Page, expect, test } from "@playwright/test";

import { confirmSend, loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// QUOTE-PDF-SEND-CONFIRM на MSW, 1440 и 390 px, axe WCAG 2.1 AA:
// — «Открыть PDF» в шапке карточки КП;
// — «Одобрить КП» с каналами и «Отправить повторно» в отчёте открывают окно «Отправить клиенту?»; «Отмена» ничего не шлёт.
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/quote-pdf-confirm), если он задан.
const WIDTHS = [1440, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await waitForMotionEnd(page);
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

const quotePath = (number: string) => `/eds/drafts/${encodeURIComponent(number)}`;

test.describe("КП: PDF для сотрудника и окно отправки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`директор: «Открыть PDF» в шапке; «Одобрить КП» → окно отправки → «Отмена», ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, quotePath("КП-2026/115"));

      await expect(page.getByRole("heading", { level: 1, name: "КП-2026/115" })).toBeVisible();
      const open = page.getByRole("button", { name: "Открыть PDF" });
      await expect(open).toBeVisible();
      await expectNoViolations(page, `шапка КП ${String(width)}`);
      await shot(page, "quote-pdf-header");

      let sent = 0;
      await page.route("**/eds/quotes/*/decision", async (route) => {
        sent += 1;
        await route.continue();
      });
      const form = page.getByRole("form", { name: "Одобрение КП" });
      await form.getByRole("button", { name: "Одобрить КП" }).click();

      const dialog = page.getByRole("dialog");
      await expect(dialog.getByText("Отправить КП-2026/115 клиенту?")).toBeVisible();
      await expect(dialog.getByText("Telegram-бот: чаты компании, Кабинет, Почта")).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Открыть PDF" })).toBeVisible();
      await expectNoViolations(page, `окно отправки ${String(width)}`);
      await shot(page, "quote-send-dialog");

      await dialog.getByRole("button", { name: "Отмена" }).click();
      await expect(dialog).toHaveCount(0);
      expect(sent).toBe(0);
    });

    test(`КП без получателя: окно говорит об этом, «Отправить» недоступна, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.addInitScript(() => {
        sessionStorage.setItem("rt.mock.no-recipient", "115");
      });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, quotePath("КП-2026/115"));
      const form = page.getByRole("form", { name: "Одобрение КП" });
      await form.getByRole("button", { name: "Одобрить КП" }).click();

      const dialog = page.getByRole("dialog");
      await expect(dialog.getByText("Получатель не выбран")).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Отправить", exact: true })).toBeDisabled();
      await expectNoViolations(page, `окно без получателя ${String(width)}`);
      await shot(page, "quote-send-no-recipient");
    });

    test(`менеджер: «Отправить повторно» в отчёте идёт через окно, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, quotePath("КП-2026/113"));

      const report = page.getByRole("list", { name: "Каналы отправки" });
      await report.getByRole("button", { name: "Отправить повторно: Почта" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByText("Отправить КП-2026/113 клиенту?")).toBeVisible();
      await expectNoViolations(page, `окно повторной отправки ${String(width)}`);
      await shot(page, "quote-resend-dialog");

      await confirmSend(page);
      await expect(
        report.getByText("Почта — передано почтовому сервису, итог ещё не пришёл"),
      ).toBeVisible();
    });
  }
});
