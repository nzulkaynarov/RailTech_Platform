import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ALERTS-REACH: оповещения о сбоях сервисов, которые никому не приходят, видны администратору — строкой над карточками «Сервисов»
// и предупреждением в блоке настроек (не блокирует сохранение). axe 0 и снимки 1440 и 390 для PR.
const WIDTHS = [1440, 390] as const;
const LINE = "Оповещения о сбоях сейчас никому не приходят.";

async function shot(page: Page, name: string): Promise<void> {
  await page.mouse.move(0, 0);
  await page.evaluate("document.getElementById('main-content')?.scrollTo(0, 0)");
  await settledScreenshot(page, name);
}

for (const width of WIDTHS) {
  test(`оповещения никому не приходят: строка в «Сервисах» и предупреждение в блоке, ${String(width)}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "admin@demo.example");

    await spaGoto(page, "/admin/integrations");
    await expect(page.getByRole("heading", { level: 2, name: "Требует внимания" })).toBeVisible();
    await expect(page.getByText(LINE)).toHaveCount(0);

    await spaGoto(page, "/admin/notifications");
    const block = page.getByRole("region", { name: "Оповещения о сбоях сервисов" });
    await expect(block).toBeVisible();
    await expect(block.getByText(LINE)).toHaveCount(0);
    await expect(block.getByText("Не чаще одного оповещения")).toHaveCount(0);

    await block.getByRole("switch", { name: "Личное сообщение админам в Telegram" }).click();
    await block.getByRole("switch", { name: "Письмо админам на почту" }).click();
    await block.getByTitle("Если в личку никому не доставлено").click();
    await page.getByTitle("Никогда").click();
    await expect(block.getByText(LINE)).toBeVisible();
    await page.evaluate(
      "document.getElementById('pf-bot-section-service_alerts')?.scrollIntoView({ block: 'center' })",
    );
    await page.mouse.move(0, 0);
    await settledScreenshot(page, "alerts-reach-block");
    await expectNoViolations(page, "блок «Оповещения о сбоях сервисов»");

    await block.getByRole("button", { name: /Сохранить/ }).click();
    await expect(page.getByText("Настройки «Оповещения о сбоях сервисов» сохранены")).toBeVisible();

    await spaGoto(page, "/admin/integrations");
    await expect(page.getByRole("heading", { level: 2, name: "Требует внимания" })).toBeVisible();
    await expect(page.getByText(LINE)).toHaveCount(1);
    await shot(page, `alerts-reach-services`);
    await expectNoViolations(page, "«Сервисы» со строкой");

    await page.getByRole("link", { name: "Настроить" }).click();
    await expect(page).toHaveURL(/\/admin\/notifications#pf-bot-section-service_alerts$/);
    await expect(
      page.getByRole("heading", { level: 2, name: "Оповещения о сбоях сервисов" }),
    ).toBeVisible();
  });
}
