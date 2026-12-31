import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// INVITE-WORDING-1: человека заводят, не приглашая. Оба способа формы, подсказка зоны и выход из карточки зоны без
// ответственного; axe 0 и снимки (`E2E_SCREENSHOT_DIR` → docs/screens/invite-wording-1/).
const WIDTHS = [1920, 1512, 1440, 1280, 390] as const;
const PANEL = "#pf-context-panel";

/** Панель формы прокручивается сама: окно высокое, чтобы поле зоны и кнопки попали в снимок. */
async function shoot(page: Page, name: string, height = 1000): Promise<void> {
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: width === 390 ? Math.min(height, 1700) : height });
    await expectNoViolations(page, `${name} ${String(width)}`);
    await settledScreenshot(page, name);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
}

test.describe("Добавить сотрудника без приглашения", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("из карточки зоны без ответственного — в форму; оба способа говорят, что произойдёт", async ({
    page,
  }) => {
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/zones");
    await page.getByRole("button", { name: "Открыть зону «Финансы»" }).click();
    const zone = page.getByRole("region", { name: "Зона «Финансы»" });
    const wayOut = zone.getByRole("link", { name: "Добавить сотрудника" });
    await expect(wayOut).toBeVisible();
    await shoot(page, "zone-way-out", 1300);

    await wayOut.click();
    await expect(page).toHaveURL(/\/admin\/org\?invite=open&panel=open$/);
    const panel = page.locator(PANEL);
    await expect(
      panel.getByRole("heading", { level: 3, name: "Добавить сотрудника" }),
    ).toBeVisible();
    await expect(panel.getByLabel("Зона ответственности (необязательно)")).toBeVisible();
    await expect(panel.getByRole("button", { name: "Отправить приглашение" })).toBeVisible();
    await shoot(page, "form-mail", 1700);

    await panel.getByRole("radio", { name: "Временным паролем, без почты" }).check();
    await expect(panel.getByText(/^Ничего не отправляется/)).toBeVisible();
    await expect(panel.getByRole("button", { name: "Создать и показать пароль" })).toBeVisible();
    await shoot(page, "form-password", 1700);
  });
});
