import { expect, test } from "@playwright/test";

import { loginAndWait } from "./support/app";

// G3: окно проверки открывается и по прямой ссылке при полной загрузке страницы (закладка, обновление, уведомление).
const AWAITING = "c0000000-0000-4000-8000-000000000144";

test.describe("окно проверки импорта по прямой ссылке", () => {
  test.skip(({ isMobile }) => isMobile, "ширина не важна");

  test("полная загрузка /eds/imports?review=<id> оставляет окно проверки", async ({ page }) => {
    await loginAndWait(page, "registrar@demo.example");
    await page.goto(`/eds/imports?review=${AWAITING}`);
    await expect(page.getByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`/eds/imports\\?review=${AWAITING}`));
  });
});
