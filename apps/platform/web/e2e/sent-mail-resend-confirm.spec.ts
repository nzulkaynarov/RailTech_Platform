import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// QUOTE-PDF-SEND-CONFIRM: «Отправить ещё раз» в «Почта → Отправленные» шлёт копию письма контрагенту — сначала окно
// (кому, тема, вложения), запрос — только после «Отправить». 1440 и 390 px, axe; снимки — в E2E_SCREENSHOT_DIR.
const WIDTHS = [1440, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await waitForMotionEnd(page);
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png` });
}

test.describe("Отправленные: повтор письма через окно", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`«Отправить ещё раз» — окно, «Отмена» без запроса, «Отправить» — один запрос, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "registrar@demo.example");
      await spaGoto(page, "/eds/mail?tab=sent");
      const rows = page
        .getByRole("table", { name: "Отправленные письма" })
        .getByRole("row")
        .filter({ hasText: "gni-mirabad@example.uz" });
      await expect(rows).toHaveCount(1);
      await page.getByRole("button", { name: /Ответ на требование о пояснениях/ }).click();
      const drawer = page.getByRole("dialog", { name: /Ответ на требование/ });
      await drawer.getByRole("button", { name: "Отправить ещё раз" }).click();

      const dialog = page.getByRole("dialog").filter({ hasText: "Отправить письмо ещё раз?" });
      await expect(dialog.getByText("gni-mirabad@example.uz")).toBeVisible();
      await expect(dialog.getByText("letter.pdf")).toBeVisible();
      await expectNoViolations(page, `окно повтора письма ${String(width)}`);
      await shot(page, "sent-mail-resend-dialog");
      await dialog.getByRole("button", { name: "Отмена" }).click();
      await expect(dialog).toHaveCount(0);
      await expect(rows).toHaveCount(1); // «Отмена» — письма в очереди не появилось

      await drawer.getByRole("button", { name: "Отправить ещё раз" }).click();
      await page
        .getByRole("dialog")
        .filter({ hasText: "Отправить письмо ещё раз?" })
        .getByRole("button", { name: "Отправить", exact: true })
        .click();
      await expect(
        page.getByText("Письмо для gni-mirabad@example.uz поставлено в очередь"),
      ).toBeVisible();
      await expect(rows).toHaveCount(2);
    });
  }
});
