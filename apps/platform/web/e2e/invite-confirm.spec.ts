import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// INVITE-CONFIRM на MSW: «Отправить ещё раз» в карточке клиента открывает окно «Кому · Как · Что уйдёт»; письмо уходит
// после «Отправить»; «Отозвать приглашение» гасит ссылку, статус — «Приглашение отозвано». Снимки 1440 и 390 с axe.
const dir = process.env["E2E_SCREENSHOT_DIR"];

for (const width of [1440, 390] as const) {
  test(
    `приглашение в Кабинет: окно отправки и отзыв, ${String(width)}`,
    { tag: "@mobile" },
    async ({ page }) => {
      test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/clients/6?panel=open&tab=card");
      const panel =
        width === 390 ? page.getByRole("dialog").last() : page.locator("#pf-context-panel");
      const invitation = panel.getByRole("region", { name: "Приглашение в кабинет" });
      await expect(invitation).toBeVisible();
      await invitation.getByRole("button", { name: "Отправить ещё раз" }).click();
      const dialog = page.getByRole("dialog", { name: "Отправить приглашение в Кабинет?" });
      await expect(dialog.getByText("Дилноза Терминалова")).toBeVisible();
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/send-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "окно отправки приглашения");
      await dialog.getByRole("button", { name: "Отправить" }).click();
      await expect(dialog).toHaveCount(0);

      await invitation.getByRole("button", { name: "Отозвать приглашение" }).click();
      const revoke = page.getByRole("dialog", { name: "Отозвать приглашение?" });
      await waitForMotionEnd(page);
      if (dir)
        await page.screenshot({ path: `${dir}/revoke-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "окно отзыва приглашения");
      await revoke.getByRole("button", { name: "Отозвать" }).click();
      await expect(invitation.getByText(/Приглашение отозвано/)).toBeVisible();
      await expect(invitation.getByRole("button", { name: "Отозвать приглашение" })).toHaveCount(0);
      await waitForMotionEnd(page);
      if (dir)
        await page.screenshot({ path: `${dir}/revoked-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "приглашение отозвано");
    },
  );
}
