import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// RESP-1: карточка лида показывает кнопки и поле ответа только по ответу CRM (`my_access`): свой лид, свободный лид
// (первый ответ берёт его сам) и лид коллеги (подсказка называет, кто ведёт и кто может). axe 0, снимки 1440 и 390.
const WIDTHS = [1440, 390] as const;

async function openLead(page: Page, lead: string): Promise<void> {
  await spaGoto(page, `/crm/leads?lead=${lead}&panel=open&tab=dialog`);
  await expect(page.getByRole("heading", { level: 3 }).first()).toBeVisible();
}

const STATES = [
  ["mine", "manager@demo.example", "L-2050"],
  ["free", "manager@demo.example", "L-2041"],
  ["colleague", "universal@demo.example", "L-2050"],
] as const;

for (const [state, email, lead] of STATES) {
  test(`карточка лида: ${state}`, async ({ page }) => {
    await loginAndWait(page, email);
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await openLead(page, lead);
      if (state === "colleague") {
        await expect(page.getByRole("button", { name: "Взять", exact: true })).toHaveCount(0);
        await expect(page.getByLabel("Сообщение клиенту")).toBeDisabled();
      } else {
        await expect(page.getByLabel("Сообщение клиенту")).toBeEnabled();
      }
      await expectNoViolations(page, `resp1 ${state} ${String(width)}`);
      await settledScreenshot(page, `lead-${state}`);
    }
  });
}
