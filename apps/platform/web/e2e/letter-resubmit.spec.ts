import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// Возвращённое письмо подаётся повторно: плашка с причиной, окно правок, письмо снова ждёт резолюции под прежним номером.
// Снимки 1440 и 390 и axe — docs/screens/letter-resubmit.
for (const width of [1440, 390] as const) {
  test(`возвращённое входящее письмо: «Отправить повторно» (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "registrar@demo.example");
    await spaGoto(page, "/eds/inbox/ВХ-99%2F26");
    await expect(page.getByRole("heading", { level: 1, name: "Письмо ВХ-99/26" })).toBeVisible();
    await expect(page.getByText("Письмо возвращено")).toBeVisible();
    await settledScreenshot(page, "letter-resubmit-returned");
    await expectNoViolations(page, `возвращённое письмо, ${String(width)}`);

    await page.getByRole("button", { name: "Отправить повторно" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await dialog.getByLabel("Что исправлено").fill("Срок ответа добавлен");
    await settledScreenshot(page, "letter-resubmit-dialog");
    await dialog.getByRole("button", { name: "Отправить повторно" }).click();

    await expect(page.getByText("Письмо возвращено")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Отправить повторно" })).toHaveCount(0);
    await settledScreenshot(page, "letter-resubmit-done");
    await expectNoViolations(page, `письмо подано повторно, ${String(width)}`);
  });
}
