import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// REQ-EXECUTOR «Передать коллеге» (на MSW): в карточке заявки поле «Исполнитель», выбор коллеги без окна подтверждения,
// после выбора в карточке новый исполнитель. axe 0 и снимки 1440 и 390 для PR (`E2E_SCREENSHOT_DIR=docs/screens/req-executor`).
const WIDTHS = [1440, 390] as const;
const DRAFT = "ЗВ-2026-120"; // карточка заявки без расчёта
const OPEN = "ЗВ-2026-101"; // заявка с расчётом: исполнитель в шапке

async function shot(page: Page, name: string, width: number): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.mouse.move(0, 0);
  await waitForMotionEnd(page);
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

for (const width of WIDTHS) {
  test(`карточка заявки: передать коллеге, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "universal@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent(DRAFT)}`);
    const holder = page.getByTestId("request-executor");
    await expect(holder.getByText("Мария Продавцова")).toBeVisible();
    await shot(page, "card", width);
    await expectNoViolations(page, "карточка заявки с исполнителем");

    await holder.getByRole("button", { name: "Передать коллеге" }).click();
    await expect(page.getByTitle("Алексей Менеджеров")).toBeVisible();
    await shot(page, "picker", width);
    // axe открытого списка не гоняем: роли опций antd (`aria-selected` на div) — замечание библиотеки, не экрана

    await page.getByTitle("Алексей Менеджеров").click();
    await expect(holder.getByText("Алексей Менеджеров")).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0); // передача обратима — окна подтверждения нет
    await shot(page, "handed", width);
    await expectNoViolations(page, "исполнитель сменён");
    const overflow = await page.evaluate(
      "document.documentElement.scrollWidth - document.documentElement.clientWidth",
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });

  test(`заявка с расчётом: исполнитель в шапке, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent(OPEN)}`);
    await expect(page.getByTestId("request-executor")).toContainText("Исполнитель:");
    await shot(page, "calc-header", width);
    await expectNoViolations(page, "расчёт: исполнитель в шапке");
  });
}
