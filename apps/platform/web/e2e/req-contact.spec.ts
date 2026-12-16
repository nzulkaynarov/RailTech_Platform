import { type Page, expect, test } from "@playwright/test";

import { confirmSend, loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// REQ-CONTACT «Сменить контакт заявки» на MSW, 1440 и 390 px, axe WCAG 2.1 AA:
// — контакт заявки удалён: окно отправки предлагает «Сменить контакт заявки», выбор человека, получатель пересчитан, «Отправить»;
// — карточка заявки: контакт выбирается из людей компании.
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/req-contact), если он задан.
const WIDTHS = [1440, 390] as const;
const DRAFT = "ЗВ-2026-120"; // черновик из передачи лида

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.mouse.move(0, 0);
  await waitForMotionEnd(page);
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

test.describe("Контакт заявки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`контакт удалён → сменить → отправить, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.addInitScript(() => {
        if (sessionStorage.getItem("rt.mock.seeded") === null) {
          sessionStorage.setItem("rt.mock.recipient-archived", "115");
          sessionStorage.setItem("rt.mock.seeded", "1");
        }
      });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
      await page
        .getByRole("form", { name: "Одобрение КП" })
        .getByRole("button", { name: "Одобрить КП" })
        .click();

      const dialog = page.getByRole("dialog");
      await expect(dialog.getByText("Контакт заявки удалён")).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Отправить", exact: true })).toBeDisabled();
      await shot(page, "send-contact-archived");

      await dialog.getByRole("button", { name: "Сменить контакт заявки" }).click();
      const picker = dialog.getByRole("combobox");
      await expectNoViolations(page, `окно: выбор контакта ${String(width)}`);
      await shot(page, "send-contact-before-pick");
      await picker.click();
      await expect(page.getByTitle("Алия Демо")).toHaveCount(0); // удалённого в выборе нет
      await shot(page, "send-contact-picker");
      await page.getByTitle("Игорь Демо").click();

      // получатель пересчитан по правилу отправки: теперь контакт заявки — выбранный человек
      await expect(dialog.getByText("Контакт заявки удалён")).toHaveCount(0);
      await expect(dialog.getByText("Игорь Демо")).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Отправить", exact: true })).toBeEnabled();
      await expectNoViolations(page, `окно: контакт сменён ${String(width)}`);
      await shot(page, "send-contact-changed");
      await confirmSend(page);
      await expect(dialog).toHaveCount(0);
    });

    test(`карточка заявки: контакт выбирается из людей компании, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent(DRAFT)}`);
      const card = page.getByTestId("request-contact-picker");
      await expect(card).toBeVisible();
      await expectNoViolations(page, `карточка заявки ${String(width)}`);
      await shot(page, "request-card");

      await card.locator(".ant-select").click();
      await page.getByTitle("Мария Тестова").click();
      await expect(page.getByText("Контакт заявки изменён")).toBeVisible();
      await shot(page, "request-card-changed");
    });
  }
});
