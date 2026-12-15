import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto, waitForMotionEnd } from "./support/app";

// OBL-1b: подписать вправе несколько человек и подписант не назван — отправитель выбирает из списка, человек без учётной
// записи помечен «вне системы». Единственный держатель без учётной записи — путь «подписано вне системы + скан».
// Снимки — 1440 и 390 (E2E_SCREENSHOT_DIR=docs/screens/obl1b-signer-choice).
const DOCS = { role: "region", name: "Документы проекта" } as const;
const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;
const WIDTHS = [1440, 390] as const;

async function noViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

async function mode(page: Page, value: "one" | "several" | "off_system"): Promise<void> {
  const status = await page.evaluate(
    (m) =>
      fetch("/api/v1/eds/projects/104/mock/signer-mode", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ mode: m }),
      }).then((r) => r.status),
    value,
  );
  expect(status).toBe(200);
}

async function toContractWithoutRequest(page: Page): Promise<void> {
  await loginAndWait(page, "accountant@demo.example");
  await spaGoto(page, PR(104));
  await expect(page.getByRole("heading", { level: 1, name: "Проект ПР-2026-104" })).toBeVisible();
  const panel = page.getByRole(DOCS.role, { name: DOCS.name });
  await panel.getByRole("button", { name: "Сформировать проект договора по КП" }).click();
  await expect(panel.getByRole("button", { name: "На подпись" })).toBeVisible();
}

test.describe("OBL-1b: подписант из реестра", () => {
  test.skip(({ isMobile }) => isMobile, "ширины 1440 и 390 переключаются внутри сценария");

  test("несколько держателей: выбор из списка, человек вне системы помечен", async ({ page }) => {
    await toContractWithoutRequest(page);
    await mode(page, "several");
    await page
      .getByRole(DOCS.role, { name: DOCS.name })
      .getByRole("button", { name: "На подпись" })
      .click();
    const dialog = page.getByRole("dialog", { name: "Кто подписывает" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("radio", { name: /Демо Директоров/ })).toBeEnabled();
    await expect(dialog.getByRole("radio", { name: /Демо Учредителева/ })).toBeDisabled();
    await expect(dialog.getByText("вне системы").first()).toBeVisible();
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await shot(page, `choose-${String(width)}`);
      await noViolations(page, `выбор подписанта, ${String(width)}`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await dialog.getByRole("radio", { name: /Демо Директоров/ }).check();
    await dialog.getByRole("button", { name: /На подпись/ }).click();
    await expect(dialog).toBeHidden();
  });

  test("единственный держатель без учётной записи: подписано вне системы + скан", async ({
    page,
  }) => {
    await toContractWithoutRequest(page);
    await mode(page, "off_system");
    await page
      .getByRole(DOCS.role, { name: DOCS.name })
      .getByRole("button", { name: "На подпись" })
      .click();
    const refusal = page.getByRole("dialog", { name: "Подпись вне системы" });
    await expect(refusal).toBeVisible();
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await shot(page, `off-system-${String(width)}`);
      await noViolations(page, `подпись вне системы, ${String(width)}`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await refusal.getByRole("button", { name: "Внести подписанный оригинал" }).click();
    const form = page.getByRole("dialog", { name: "Подписанный оригинал" });
    await expect(form).toBeVisible();
    await form.getByRole("combobox").click();
    await page.getByTitle(/Демо Учредителева/).click();
    await form.getByLabel("Дата подписания").fill("01.12.2026");
    await form.getByLabel("Дата подписания").press("Enter");
    await form.locator('input[type="file"]').setInputFiles({
      name: "dogovor.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4 demo scan"),
    });
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await shot(page, `original-form-${String(width)}`);
      await noViolations(page, `внести оригинал, ${String(width)}`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await form.getByRole("button", { name: "Внести" }).click();
    await expect(form).toBeHidden();
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    await expect(panel.getByText("Демо Учредителева", { exact: false })).toBeVisible();
    await expect(panel.getByText("вне системы").first()).toBeVisible();
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await shot(page, `recorded-${String(width)}`);
      await noViolations(page, `оригинал внесён, ${String(width)}`);
    }
  });

  test("договор по шаблону: подписать от компании с выбором подписанта, затем договор у клиента", async ({
    page,
  }) => {
    await page.addInitScript(`window.localStorage.setItem("rt-pf-mock-contract-template", "on");`);
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, PR(104));
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    await panel.getByRole("button", { name: "Сформировать проект договора по КП" }).click();
    await panel.getByRole("button", { name: "Подписать от компании" }).click();
    const dialog = page.getByRole("dialog", { name: "Кто подписывает от компании" });
    await expect(dialog).toBeVisible();
    // без выбора подписи нет
    await expect(dialog.getByRole("button", { name: "Подписать от компании" })).toBeDisabled();
    await dialog.getByRole("combobox").click();
    await page
      .getByTitle(/Демо Директоров/)
      .first()
      .click();
    await shot(page, "sign-ours-pick-1440");
    await page.setViewportSize({ width: 390, height: 900 });
    await shot(page, "sign-ours-pick-390");
    await page.setViewportSize({ width: 1440, height: 900 });
    await dialog.getByRole("button", { name: "Подписать от компании" }).click();
    await expect(dialog).toBeHidden();
    await expect(panel.getByRole("button", { name: "Подписать от компании" })).toHaveCount(0);
    // наша подпись поставлена с подписантом, и договор ушёл клиенту сам (автоотправка после подписи)
    await expect(panel.getByText("Договор у контрагента. Ждём ответ.")).toBeVisible();
    await expect(panel.getByRole("list", { name: "Путь договора" })).toContainText(
      /Наша подпись\s*готово/,
    );
  });
});
