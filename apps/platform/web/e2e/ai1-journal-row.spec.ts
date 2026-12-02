import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import path from "node:path";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// ИИ-1 (ADR-0035): проблема «Журнал ИИ не ведётся» в «Настройки · Состояние» (карточка «Внешние сервисы») на MSW:
// одна строка «Журнал ИИ» простыми словами, без названия поставщика; снимок строки и страницы на 1512 и 390, axe без нарушений.
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/ai1), если он задан.
for (const width of [1512, 390] as const) {
  test(`«Журнал ИИ не ведётся» в Состоянии на ${String(width)}: строка, подсказка хостингу, axe`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/integrations?card=services&panel=open");
    const row = page.locator("#pf-context-panel li", { hasText: "Журнал ИИ" }).first();
    await expect(row).toBeVisible();
    await expect(
      row.getByText(/Журнал ИИ не ведётся: модели вызываются, а записи не появляются/),
    ).toBeVisible();
    await expect(
      row.getByText(/Отправьте ему: «Проверить, что сервис журнала ИИ запущен/),
    ).toBeVisible();
    await expect(
      page.locator("#pf-context-panel").getByText("Журнал ИИ", { exact: true }),
    ).toHaveCount(1);
    await expect(row).not.toContainText(/Langfuse|шлюз|обработчик|litellm|\.env/i);
    await row.scrollIntoViewIfNeeded();

    await waitForMotionEnd(page);
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(
      results.violations.map(
        (v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`,
      ),
    ).toEqual([]);

    const dir = process.env["E2E_SCREENSHOT_DIR"];
    if (dir) {
      mkdirSync(dir, { recursive: true });
      await page.waitForTimeout(500);
      await row.screenshot({ path: path.join(dir, `journal-row-${String(width)}.png`) });
      await page.screenshot({ path: path.join(dir, `journal-page-${String(width)}.png`) });
    }
  });
}
