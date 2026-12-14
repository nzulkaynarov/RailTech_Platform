import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { chooseOption, fillDate } from "./support/fields";
import { expectNoViolations } from "./support/axe";

// ACCESS-ZONES-SIGNING: отказ правила «не больше, чем имеешь сам» на зонах ответственности и правах подписи —
// причина одной строкой. Отказ даёт мок по флагу `rt-pf-mock-grant-denied` (сервер проверяют тесты CRM и BFF).
// axe 0 и снимки 1440 и 390 (`E2E_SCREENSHOT_DIR` → docs/screens/access-zones-signing/).
const WIDTHS = [1440, 390] as const;

async function deny(page: Page, kind: "zone" | "self"): Promise<void> {
  await page.addInitScript(
    `window.localStorage.setItem("rt-pf-mock-grant-denied", ${JSON.stringify(kind)});`,
  );
}

async function shoot(page: Page, name: string): Promise<void> {
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await expectNoViolations(page, `${name} ${String(width)}`);
    await settledScreenshot(page, name);
  }
}

test.describe("ACCESS-ZONES-SIGNING", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("зона: назначение выше своего уровня — отказ одной строкой", async ({ page }) => {
    await deny(page, "zone");
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, "/admin/zones");
    await page.getByRole("button", { name: "Открыть зону «Финансы»" }).click();
    const panel = page.getByRole("region", { name: "Зона «Финансы»" });
    await chooseOption(panel.getByRole("combobox", { name: "Ответственный" }), "Демо Бухгалтеров");
    await panel.getByRole("button", { name: "Сохранить" }).click();
    await expect(panel.getByText(/^Вы не можете выдать больше, чем имеете сами: /)).toBeVisible();
    await shoot(page, "zones-denied");
  });

  test("подпись: полномочие себе — отказ одной строкой", async ({ page }) => {
    await deny(page, "self");
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/signing");
    await page.getByRole("button", { name: "Выдать полномочие" }).first().click();
    const drawer = page.getByRole("dialog", { name: "Выдать полномочие подписи" });
    await chooseOption(
      drawer.getByRole("combobox", { name: "Сотрудник" }),
      "Демо Снабженцев · Специалист по снабжению",
    );
    await chooseOption(drawer.getByRole("combobox", { name: "Что подписывает" }), "Счёт");
    await drawer.getByRole("radio", { name: "Приказ" }).check();
    await drawer.getByLabel("Номер").fill("21-к");
    await fillDate(drawer.getByLabel("Дата выдачи"), "2026-10-01");
    await drawer.getByRole("button", { name: "Сохранить" }).click();
    await expect(
      drawer.getByText("Выдать полномочие себе может только владелец платформы."),
    ).toBeVisible();
    await drawer
      .getByText("Выдать полномочие себе может только владелец платформы.")
      .scrollIntoViewIfNeeded();
    await shoot(page, "signing-denied");
  });
});
