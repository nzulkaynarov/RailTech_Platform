import { expect, test } from "@playwright/test";

import { expectNoViolations } from "./support/axe";
import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";

// СОПОСТ-1 на MSW: «Похоже: …» с предупреждением о числах, сравнение «клиент — каталог» до выбора,
// предупреждение остаётся у выбранной строки, слова клиента возвращаются; снимки 1440 и 390, axe без нарушений.
const NUMBER = "ЗВ-2026-097";
const ASKED = "Насос центробежный 5 кВт";
const NOTE = "Не совпадает кВт: клиент 5, каталог 7,5";

for (const [width, height] of [
  [1440, 900],
  [390, 844],
] as const) {
  test(`сравнение до выбора, предупреждение, возврат слов клиента, ${String(width)} px`, async ({
    page,
  }) => {
    await loginAndWait(page, "supply@demo.example");
    await page.setViewportSize({ width, height });
    await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
    ).toBeVisible();

    await page.getByRole("button", { name: "Добавить строку" }).click();
    const form = page.getByRole("region", { name: "Новая строка расчёта" });
    await form.getByLabel("Наименование").fill(ASKED);
    await form.getByRole("button", { name: "Добавить" }).click();
    await expect(page.getByText(NOTE, { exact: true }).first()).toBeVisible();
    await settledScreenshot(page, `match-hint-${String(width)}`);

    await page
      .getByRole("button", { name: /^Сравнить и выбрать позицию каталога/ })
      .first()
      .click();
    const dialog = page.getByRole("dialog", { name: "Сопоставление с каталогом" });
    await expect(dialog.getByText(NOTE, { exact: true })).toBeVisible();
    await settledScreenshot(page, `match-compare-${String(width)}`);
    await expectNoViolations(page, `сравнение с каталогом, ${String(width)} px`);

    await dialog.getByRole("button", { name: /^Выбрать «Насос/ }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText(NOTE, { exact: true }).first()).toBeVisible();
    await expect(
      page.getByRole("button", { name: /^Вернуть слова клиента/ }).first(),
    ).toBeVisible();
    await settledScreenshot(page, `match-picked-${String(width)}`);
    await expectNoViolations(page, `выбрано с предупреждением, ${String(width)} px`);

    await page
      .getByRole("button", { name: /^Вернуть слова клиента/ })
      .first()
      .click();
    await expect(page.locator(".pf-calc-position").getByText(NOTE, { exact: true })).toHaveCount(0);
  });
}
