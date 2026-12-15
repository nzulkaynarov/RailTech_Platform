import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// CALC-PARSE-REQUEST-FILE: в окне «Разбор заявки» сверху — файл, приложенный к заявке; «Разобрать» берёт его по номеру,
// без повторной загрузки. 1440 и 390 px, axe (WCAG 2.1 AA).
const WIDTHS = [1440, 390];

for (const width of WIDTHS) {
  test(`окно «Разбор заявки» с файлом заявки, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent("RQ-2026-197")}?parse=1`);
    const dialog = page.getByRole("dialog", { name: "Разбор заявки" });
    const files = dialog.getByRole("list", { name: "Файлы заявки" });
    await expect(files.getByText(/spec\.pdf/)).toBeVisible();
    await files.getByRole("button", { name: "Разобрать файл spec.pdf" }).click();
    await expect(dialog.getByText(/Импорт IMP-/)).toBeVisible();
    await expect(dialog.getByText("Обследование насосного агрегата · 6 шт.")).toBeVisible();
    await waitForMotionEnd(page);
    const number =
      (await dialog.getByTestId("legacy-import").textContent())?.replace("Импорт ", "") ?? "";
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    if (dir)
      await page.screenshot({
        path: `${dir}/calc-parse-request-file-${String(width)}.png`,
        fullPage: true,
      });
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(results.violations.map((v) => v.id)).toEqual([]);
    const overflow = await page.evaluate(
      "document.documentElement.scrollWidth > document.documentElement.clientWidth",
    );
    expect(overflow).toBe(false);

    // Основной путь: номер заявки в ключе источника — из карточки импорта есть переход к расчёту
    await dialog.getByRole("button", { name: "Отмена" }).click();
    await spaGoto(page, "/eds/imports");
    await page.getByRole("link", { name: new RegExp(`Открыть импорт ${number}`) }).click();
    const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
    const open = panel.getByRole("link", { name: "Открыть расчёт" });
    await expect(open).toBeVisible();
    await expect(open).toHaveAttribute("href", /\/erp\/calc\/RQ-2026-197/);
  });

  test(`разбор без импорта: «Разобрать ещё раз», ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent("RQ-2026-197")}?parse=1`);
    const dialog = page.getByRole("dialog", { name: "Разбор заявки" });
    await dialog.getByRole("button", { name: "Разобрать файл spec.pdf" }).click();
    await expect(dialog.getByText("Обследование насосного агрегата · 6 шт.")).toBeVisible();
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    // Разбор остался без импорта (страница вернулась из кеша переходов): «Добавить выбранные» недоступна,
    // предлагается «Разобрать ещё раз»
    await page.evaluate(
      `window.dispatchEvent(new Event("pagehide"));
       const back = new Event("pageshow");
       Object.defineProperty(back, "persisted", { value: true });
       window.dispatchEvent(back);`,
    );
    await expect(dialog.getByText(/без записи в архиве/)).toBeVisible();
    await expect(dialog.getByRole("button", { name: /Добавить выбранные/ })).toBeDisabled();
    await expect(dialog.getByRole("button", { name: "Разобрать ещё раз" })).toBeEnabled();
    await waitForMotionEnd(page);
    if (dir)
      await page.screenshot({
        path: `${dir}/calc-parse-request-file-lost-${String(width)}.png`,
        fullPage: true,
      });
    const lost = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(lost.violations.map((v) => v.id)).toEqual([]);
  });
}
