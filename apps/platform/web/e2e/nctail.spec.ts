import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// NOT-CLIENT-TAIL на MSW: роль «Клиент» уже выключена, а открытая клиентская заявка осталась — «Не клиент» на карточке
// всё равно есть и доводит дело; потом кнопка уходит. Снимки 1512 и 390 с axe.
const dir = process.env["E2E_SCREENSHOT_DIR"];

for (const width of [1512, 390] as const) {
  test(
    `«Не клиент» при выключенной роли: клиентский след, ${String(width)}`,
    { tag: "@mobile" },
    async ({ page }) => {
      test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await page.evaluate(`window.__rtMockClientLeftover?.("1004")`);
      await spaGoto(page, "/crm/clients/4?panel=open&tab=card");
      const roles = page.getByRole("list", { name: "Роли" });
      await expect(roles.getByText("Клиент", { exact: true })).toBeHidden();
      await expect(page.getByRole("button", { name: "Не клиент" })).toBeVisible();
      await waitForMotionEnd(page);
      if (dir)
        await page.screenshot({
          path: `${dir}/nctail-before-${String(width)}.png`,
          fullPage: true,
        });
      await expectNoViolations(page, "роль выключена, след остался");

      await page.getByRole("button", { name: "Не клиент" }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Снять роль" }).click();
      await expect(page.getByRole("button", { name: "Не клиент" })).toBeHidden();
      await waitForMotionEnd(page);
      if (dir)
        await page.screenshot({ path: `${dir}/nctail-after-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "после «Не клиент»");
    },
  );
}
