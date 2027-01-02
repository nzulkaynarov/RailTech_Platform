import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// AI-KEY-ONE-1 на MSW: один ключ провайдера вводится один раз. Панель «Модели ИИ», форма ключа, итог и строка
// «Требует внимания»; axe и снимки для PR.
const WIDTHS = [1920, 1512, 1280, 390] as const;

async function expectNoViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

for (const width of WIDTHS) {
  test(`один ключ — одно место на ${String(width)}`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/integrations");
    const row = page.locator("li[data-group]").filter({ hasText: "Ключ OpenAI отклонён" });
    await expect(row.getByRole("button", { name: /Сменить ключ/ })).toBeVisible();
    await row.scrollIntoViewIfNeeded();
    await settledScreenshot(page, "attention");

    await spaGoto(page, "/admin/integrations?card=models&panel=open");
    const panel = page.locator("#pf-context-panel");
    const providers = panel.getByRole("list", { name: "Ключи провайдеров" });
    await expect(providers.getByRole("listitem")).toHaveCount(3);
    await expectNoViolations(page, `panel ${String(width)}`);
    await settledScreenshot(page, "panel");

    await providers.getByRole("button", { name: "Сменить ключ: OpenAI" }).click();
    const form = providers.getByRole("form", { name: "Новый ключ OpenAI" });
    await form.getByLabel("Новый ключ").fill("demo-provider-key-91zx");
    await form.getByLabel("Ваш пароль администратора").fill("demo-pass-1");
    await form.getByRole("button", { name: "Применить ключ" }).scrollIntoViewIfNeeded();
    await expectNoViolations(page, `form ${String(width)}`);
    await settledScreenshot(page, "form");

    await form.getByRole("button", { name: "Применить ключ" }).click();
    await expect(providers.getByText(/Ключ принят для ролей/)).toBeVisible();
    await expect(page.locator("body")).not.toContainText("demo-provider-key-91zx");
    await expectNoViolations(page, `done ${String(width)}`);
    await settledScreenshot(page, "done");

    await panel.getByRole("button", { name: "Сменить модель: Диалог с клиентом" }).click();
    const role = panel.getByRole("form", { name: "Сменить модель: Диалог с клиентом" });
    await role.getByRole("button", { name: "Сменить модель" }).scrollIntoViewIfNeeded();
    await expectNoViolations(page, `role ${String(width)}`);
    await settledScreenshot(page, "role");

    // другой провайдер: до нажатия сказано, что нужен его ключ, поле открыто, кнопка недоступна
    await role.locator(".ant-select").first().click();
    await page.getByTitle("Google Gemini").click();
    await expect(role.getByText(/Провайдер другой — введите ключ Google Gemini/)).toBeVisible();
    await expect(role.getByRole("button", { name: "Сменить модель" })).toBeDisabled();
    await role.getByRole("button", { name: "Сменить модель" }).scrollIntoViewIfNeeded();
    await waitForMotionEnd(page);
    await expectNoViolations(page, `role moved ${String(width)}`);
    await settledScreenshot(page, "role-moved");
  });
}
