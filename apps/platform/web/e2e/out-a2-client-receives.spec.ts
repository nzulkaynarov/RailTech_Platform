import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// OUT-A2 (программа OUTBOX, DECISIONS 2026-12-16): кто получит и как — до нажатия: у счёта и договора это окно «Отправка»
// (OUT-B) и акта (OUT-C), у отметок поставки — строка «Клиенту уйдёт». Описание приходит с сервера (моки повторяют ответ ERP). Снимки 1440 и 390 и axe —
// `docs/screens/out-a2` (`E2E_SCREENSHOT_DIR`).
const WIDTHS = [1440, 390] as const;

for (const width of WIDTHS) {
  test(`счёт-черновик: до отправки окно «Отправка» называет, кто получит и как (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, "/eds/payments?show=to_issue");
    await page.getByRole("link", { name: "Показать счёт СЧ-2026/143 в боковом окне" }).click();
    await page
      .getByRole("form", { name: "Выставить счёт" })
      .getByRole("button", { name: "Выставить счёт" })
      .click();
    const dialog = page.getByRole("dialog", { name: "Выставить и отправить счёт клиенту?" });
    await expect(dialog.getByText("Азамат Тестов")).toBeVisible();
    await expect(dialog.getByText("Почта, Кабинет")).toBeVisible();
    await expect(dialog.getByText(/PDF формируется при выставлении/)).toBeVisible();
    await settledScreenshot(page, "invoice-issue");
    await expectNoViolations(page, `счёт-черновик, ${String(width)}`);
  });

  test(`проект: договор до отправки — окно «Отправка» называет получателя и канал (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
    await expect(page.getByRole("heading", { level: 1, name: "Проект ПР-2026-111" })).toBeVisible();
    await page
      .getByRole("region", { name: "Документы проекта" })
      .getByRole("button", { name: "На согласование клиенту" })
      .click();
    const dialog = page.getByRole("dialog", { name: /Отправить договор .* клиенту\?/ });
    await expect(dialog.getByText("Азамат Тестов")).toBeVisible();
    await expect(dialog.getByText("Почта, Кабинет")).toBeVisible();
    await settledScreenshot(page, "project-card");
    await expectNoViolations(page, `карточка проекта, ${String(width)}`);
  });

  test(`проект: поставка и акт — «Клиенту уйдёт» и окно акта (${String(width)})`, async ({
    page,
  }) => {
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
    await expect(dialog.getByTestId("client-receives")).toContainText("доставлен");
    await dialog.getByRole("button", { name: "Сохранить" }).click();
    await expect(dialog).toHaveCount(0);
    // OUT-C: у акта вместо строки «Клиенту уйдёт» — то же окно «Отправка», что у счёта и договора
    await page.getByRole("button", { name: "Выпустить акт по проекту" }).click();
    const sendWindow = page.getByRole("dialog", { name: "Выпустить и отправить акт клиенту?" });
    await expect(sendWindow.getByText("Почта, Кабинет")).toBeVisible();
    await settledScreenshot(page, "project-act");
    await expectNoViolations(page, `проект: поставка и акт, ${String(width)}`);
  });
}
