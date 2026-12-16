import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto, waitForMotionEnd } from "./support/app";

// OBL-PAPER-FIX: на странице договора одна форма «Внести подписанный оригинал»; окно показывает список подписантов, а
// когда реестр не подключён — говорит об этом, не «Повторите позже». Снимки 1440 и 390 (E2E_SCREENSHOT_DIR=docs/screens/obl-paper-fix).
const DOCS = { role: "region", name: "Документы проекта" } as const;
const WIDTHS = [1440, 390] as const;
// 105 — наша подпись ещё не стоит (подписант из реестра); 106 — подписали в EDS, ждём скан клиента (режим «скан клиента»)
const PR = `/eds/projects/${encodeURIComponent("ПР-2026-105")}`;
const PR_OURS = `/eds/projects/${encodeURIComponent("ПР-2026-106")}`;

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

async function registry(page: Page, mode: "ok" | "unavailable" | "not_configured"): Promise<void> {
  const status = await page.evaluate(
    (m) =>
      fetch("/api/v1/eds/projects/106/mock/registry", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ mode: m }),
      }).then((r) => r.status),
    mode,
  );
  expect(status).toBe(200);
}

test.describe("OBL-PAPER-FIX: одна форма и честная причина", () => {
  test.skip(({ isMobile }) => isMobile, "ширины 1440 и 390 переключаются внутри сценария");

  test("страница договора: одна форма, окно со списком подписантов вносит оригинал", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, PR);
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    await expect(panel.getByRole("button", { name: "Внести подписанный оригинал" })).toHaveCount(1);
    await expect(panel.getByRole("button", { name: "Отметить: подписан" })).toHaveCount(0);
    await expect(panel.getByLabel("Скан подписанного договора")).toHaveCount(0);
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await shot(page, `page-${String(width)}`);
      await noViolations(page, `страница договора, ${String(width)}`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await panel.getByRole("button", { name: "Внести подписанный оригинал" }).click();
    const form = page.getByRole("dialog", { name: "Подписанный оригинал" });
    await form.getByRole("combobox").click();
    await expect(page.getByTitle(/Демо Директоров/)).toBeVisible();
    await expect(page.getByTitle(/Демо Учредителева/)).toBeVisible();
    await page.getByTitle(/Демо Директоров/).click();
    await form.getByLabel("Дата подписания").fill("01.12.2026");
    await form.getByLabel("Дата подписания").press("Enter");
    await form.locator('input[type="file"]').setInputFiles({
      name: "dogovor.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4 demo scan"),
    });
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await shot(page, `dialog-${String(width)}`);
      await noViolations(page, `окно оригинала, ${String(width)}`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await form.getByRole("button", { name: "Внести" }).click();
    await expect(form).toBeHidden();
    await expect(panel.getByText("Демо Директоров", { exact: false })).toBeVisible();
  });

  test("реестр не подключён: окно говорит «Повтор не поможет»", async ({ page }) => {
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, PR);
    await registry(page, "not_configured");
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    await panel.getByRole("button", { name: "Внести подписанный оригинал" }).click();
    const form = page.getByRole("dialog", { name: "Подписанный оригинал" });
    await expect(form.getByText(/Повтор не поможет/).first()).toBeVisible();
    await expect(form.getByText(/Повторите позже/)).toHaveCount(0);
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await shot(page, `not-configured-${String(width)}`);
      await noViolations(page, `реестр не подключён, ${String(width)}`);
    }
    await registry(page, "ok");
  });

  test("наша подпись уже стоит: окно просит только скан клиента и дату, подписант остаётся", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, PR_OURS);
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    await expect(panel.getByRole("button", { name: "Внести подписанный оригинал" })).toHaveCount(1);
    await expect(panel.getByRole("button", { name: "Отметить: подписан" })).toHaveCount(0);
    await panel.getByRole("button", { name: "Внести подписанный оригинал" }).click();
    const form = page.getByRole("dialog", { name: "Скан, подписанный клиентом" });
    await expect(form).toBeVisible();
    await expect(form.getByText("Кто подписал")).toHaveCount(0);
    await form.getByLabel("Дата подписания").fill("01.12.2026");
    await form.getByLabel("Дата подписания").press("Enter");
    await form.locator('input[type="file"]').setInputFiles({
      name: "dogovor.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4 demo scan"),
    });
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await shot(page, `client-scan-${String(width)}`);
      await noViolations(page, `скан клиента, ${String(width)}`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await form.getByRole("button", { name: "Внести" }).click();
    await expect(form).toBeHidden();
    // подписант и время нашей подписи — как были
    await expect(panel.locator("dd", { hasText: "Рахимов А., директор" })).toBeVisible();
  });
});
