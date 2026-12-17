import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// OUT-A2 (программа OUTBOX, DECISIONS 2026-12-16): «Клиент получит: …» до нажатия — у «Выставить счёт», «Отправить клиенту»,
// выставления акта и отметок поставки. Описание приходит с сервера (моки повторяют ответ ERP). Снимки 1440 и 390 и axe —
// `docs/screens/out-a2` (`E2E_SCREENSHOT_DIR`).
const WIDTHS = [1440, 390] as const;

for (const width of WIDTHS) {
  test(`счёт-черновик: до «Выставить счёт» видно, что получит клиент (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, "/eds/payments?show=to_issue");
    await page.getByRole("link", { name: "Показать счёт СЧ-2026/143 в боковом окне" }).click();
    const line = page.getByTestId("client-receives");
    await expect(line).toContainText("Клиенту уйдёт: «Счёт № СЧ-2026/143 на оплату»");
    await expect(line).toContainText(
      "Азамат Тестов (письмо с PDF, Кабинет, Мессенджер, если клиент подключён)",
    );
    await settledScreenshot(page, "invoice-issue");
    await expectNoViolations(page, `счёт-черновик, ${String(width)}`);
  });

  test(`проект: договор, акт и поставка называют, что получит клиент (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
    await expect(page.getByRole("heading", { level: 1, name: "Проект ПР-2026-111" })).toBeVisible();
    await expect(page.getByTestId("client-receives").first()).toBeVisible();
    await page.getByTestId("client-receives").first().scrollIntoViewIfNeeded();
    await settledScreenshot(page, "project-card");
    await expectNoViolations(page, `карточка проекта, ${String(width)}`);
  });

  test(`проект: поставка и акт — строки «Клиенту уйдёт» (${String(width)})`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-098")}`);
    await expect(page.getByRole("heading", { level: 1, name: "Проект ПР-2026-098" })).toBeVisible();
    const delivery = page.getByTestId("client-receives").filter({ hasText: "срок поставки" });
    await expect(delivery).toContainText("Мессенджер, если клиент подключён");
    await delivery.scrollIntoViewIfNeeded();
    await settledScreenshot(page, "project-delivery");
    await page.getByRole("button", { name: "Доставлено" }).click();
    const dialog = page.getByRole("dialog", { name: "Доставлено клиенту" });
    await dialog.getByRole("button", { name: "Сохранить" }).click();
    await expect(dialog).toHaveCount(0);
    const act = page.getByTestId("client-receives").filter({ hasText: "Акт" });
    await expect(act.first()).toContainText("Клиенту уйдёт: «Акт");
    await act.first().scrollIntoViewIfNeeded();
    await settledScreenshot(page, "project-act");
    await expectNoViolations(page, `проект: поставка и акт, ${String(width)}`);
  });
}
