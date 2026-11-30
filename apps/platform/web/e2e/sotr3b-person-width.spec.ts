import { expect, test } from "@playwright/test";

import { expectNoViolations } from "./support/axe";
import { loginAndWait, spaGoto } from "./support/app";
import { measureFit } from "./support/layout";

// СОТР-3б: страница сотрудника с самым длинным именем и должностью и пятью ролями помещается в окно: правая колонка
// внутри окна, «Назначить» видна целиком, страница не ползёт вбок. На MSW; снимки — если задан E2E_SCREENSHOT_DIR.
const SIZES = [
  { width: 1512, height: 982 },
  { width: 1920, height: 1080 },
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
] as const;

for (const { width, height } of SIZES) {
  test(`страница сотрудника с длинным именем помещается в окно, ${String(width)} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/org/u-demo-longname");
    const root = page.getByTestId("cap-page");
    await expect(
      root.getByRole("heading", { level: 1, name: /Абдурахмонходжаев-Мирзаалиев/ }),
    ).toBeVisible();
    const deputy = root.getByTestId("employee-deputy");
    const assign = deputy.getByRole("button", { name: /Назначить$/ });
    await assign.scrollIntoViewIfNeeded();
    await expect(assign).toBeVisible();

    const side = root.locator(".pf-cap-side");
    const box = await side.boundingBox();
    const btn = await assign.boundingBox();
    expect(box).not.toBeNull();
    expect(btn).not.toBeNull();
    if (box && btn) {
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width + 0.5);
      expect(btn.x).toBeGreaterThanOrEqual(0);
      expect(btn.x + btn.width).toBeLessThanOrEqual(width + 0.5);
    }
    expect((await measureFit(page)).page).toBeLessThanOrEqual(1);
    // Поля замещения в узкой колонке идут друг под другом
    const from = await deputy.getByLabel("С даты").boundingBox();
    const to = await deputy.getByLabel("По дату").boundingBox();
    if (from && to && width >= 1100) expect(to.y).toBeGreaterThan(from.y);
    await expectNoViolations(page, `сотрудник, ${String(width)} px`);

    const dir = process.env["E2E_SCREENSHOT_DIR"];
    if (dir) {
      await root.getByRole("heading", { level: 1 }).scrollIntoViewIfNeeded();
      await page.screenshot({ path: `${dir}/long-name-${String(width)}.png` });
      await page.screenshot({ path: `${dir}/long-name-full-${String(width)}.png`, fullPage: true });
    }
  });
}

// Короткое имя — для сравнения на снимках (расположение не должно измениться)
for (const width of [1512, 390] as const) {
  test(`страница сотрудника с коротким именем, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 982 });
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/org/u-demo-accountant");
    await expect(page.getByTestId("cap-page").getByRole("heading", { level: 1 })).toBeVisible();
    expect((await measureFit(page)).page).toBeLessThanOrEqual(1);
    await expectNoViolations(page, `сотрудник, коротко, ${String(width)} px`);
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    if (dir) await page.screenshot({ path: `${dir}/short-name-${String(width)}.png` });
  });
}
