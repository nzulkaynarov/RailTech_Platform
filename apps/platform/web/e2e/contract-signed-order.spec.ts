import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import {
  loginAndWait,
  settledScreenshot as shot,
  spaGoto,
  waitForMotionEnd,
  confirmSend,
} from "./support/app";
import { enterClientScan } from "./support/clientScan";
import { chooseOption } from "./support/fields";

// Договор: подпись нашей стороны и согласование клиента — в любом порядке. Два сценария до «Договор подписан»:
// клиент согласовал первым, потом подписали мы; мы подписали первыми, отправили клиенту, он согласовал. В каждом шаге
// однострочное состояние называет, чего не хватает, а строки «Согласован клиентом» и «Подписан нами» говорят факты.
// Шаги EDS мок двигает служебным запросом `mock/signing-step`. Снимки — 1512×982 и 390×844.
const DOCS = { role: "region", name: "Документы проекта" } as const;
const WIDTHS = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
];
const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;

async function settled(page: Page, name: string): Promise<void> {
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  for (const size of WIDTHS) {
    await page.setViewportSize(size);
    await shot(page, `${name}-${String(size.width)}`);
  }
  await page.setViewportSize(WIDTHS[0] ?? { width: 1512, height: 982 });
}

async function expectNoViolations(page: Page, context: string): Promise<void> {
  for (const size of WIDTHS) {
    await page.setViewportSize(size);
    await waitForMotionEnd(page);
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(
      results.violations.map(
        (v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`,
      ),
      `${context}, ${String(size.width)}`,
    ).toEqual([]);
  }
  await page.setViewportSize(WIDTHS[0] ?? { width: 1512, height: 982 });
}

async function openProject(page: Page, n: number): Promise<void> {
  await spaGoto(page, PR(n));
  await expect(
    page.getByRole("heading", { level: 1, name: `Проект ПР-2026-${String(n).padStart(3, "0")}` }),
  ).toBeVisible();
}

/** Подписал уполномоченный в EDS, экран не участвует; карточку читаем заново. */
async function edsSigned(page: Page, n: number): Promise<void> {
  const status = await page.evaluate(
    (id) =>
      fetch(`/api/v1/eds/projects/${String(id)}/mock/signing-step`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ visas: "signed" }),
      }).then((r) => r.status),
    n,
  );
  expect(status).toBe(200);
  await page.waitForTimeout(5_500); // кеш карточки живёт `staleTime` клиента
  await spaGoto(page, "/eds/projects");
  await expect(page.getByRole("heading", { level: 1, name: /Проекты/ })).toBeVisible();
  await openProject(page, n);
}

async function agree(page: Page, n: number): Promise<void> {
  const panel = page.getByRole(DOCS.role, { name: DOCS.name });
  await chooseOption(panel.getByLabel("Как клиент сообщил"), "почта");
  await panel.getByLabel("Кто со стороны клиента").fill("Каримов А., снабженец");
  await panel.getByRole("button", { name: "Отметить: согласован клиентом" }).click();
  expect(n).toBeGreaterThan(0);
}

async function markSigned(page: Page): Promise<void> {
  const panel = page.getByRole(DOCS.role, { name: DOCS.name });
  await enterClientScan(page, panel);
  await expect(panel.getByText("Подписан", { exact: true }).first()).toBeVisible();
  await expect(panel.getByText(/Ждёт/)).toHaveCount(0);
  // наша подпись и подписант остались как были: скан клиента их не перезаписывает
  await expect(panel.locator("dd", { hasText: "Рахимов А., директор" }).first()).toBeVisible();
}

test.describe("Договор: любой порядок подписи и согласования", () => {
  test.skip(({ isMobile }) => isMobile, "ширины 1512 и 390 переключаются внутри сценария");

  test("клиент согласовал первым, потом подписали мы", async ({ page }) => {
    await loginAndWait(page, "accountant@demo.example");
    await page.setViewportSize(WIDTHS[0] ?? { width: 1512, height: 982 });
    await openProject(page, 111); // визы собраны, не отправлен
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    await panel.getByRole("button", { name: "На согласование клиенту" }).click();
    await confirmSend(page);
    await expect(panel.getByText(/Договор у контрагента\./)).toBeVisible();
    await agree(page, 111);

    // согласовал клиент: не хватает нашей подписи
    await expect(panel.getByText(/Ждёт нашей подписи\./)).toBeVisible();
    await expect(panel.locator("dt", { hasText: "Подписан нами" })).toHaveCount(0);
    await expect(panel.locator("dt", { hasText: "Согласован клиентом" })).toBeVisible();
    await expect(panel.getByText("Отмечено сотрудником")).toBeVisible();
    await settled(page, "client-first-awaits-ours");
    await expectNoViolations(page, "клиент первым: ждёт нашей подписи");

    // подписали мы: осталось отметить подпись клиента
    await edsSigned(page, 111);
    await expect(panel.getByText(/наша подпись уже есть\. Ждём подписи клиента/)).toBeVisible();
    await expect(panel.locator("dt", { hasText: "Подписан нами" })).toBeVisible();
    await expect(panel.locator("dd", { hasText: "Рахимов А., директор" })).toContainText(
      "21.11.2026",
    );
    await settled(page, "client-first-signed-ours");
    await expectNoViolations(page, "клиент первым: подписали мы");

    await markSigned(page);
  });

  test("мы подписали первыми, отправили клиенту, он согласовал", async ({ page }) => {
    await loginAndWait(page, "accountant@demo.example");
    await page.setViewportSize(WIDTHS[0] ?? { width: 1512, height: 982 });
    await openProject(page, 104);
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    await panel.getByRole("button", { name: "Сформировать проект договора по КП" }).click();
    await panel.getByRole("button", { name: "На подпись" }).click();
    await expect(panel.getByText("На визах", { exact: true })).toBeVisible();
    await edsSigned(page, 104);
    await expect(panel.locator("dt", { hasText: "Подписан нами" })).toBeVisible();

    // отправили клиенту: не хватает его согласования
    await panel.getByRole("button", { name: "На согласование клиенту" }).click();
    await confirmSend(page);
    await expect(panel.getByText(/Подписан нами\. Ждёт согласования клиента\./)).toBeVisible();
    await expect(panel.locator("dd", { hasText: "Рахимов А., директор" })).toContainText(
      "21.11.2026",
    );
    await settled(page, "ours-first-awaits-client");
    await expectNoViolations(page, "мы первыми: ждёт согласования клиента");

    await agree(page, 104);
    await expect(panel.getByText(/наша подпись уже есть\. Ждём подписи клиента/)).toBeVisible();
    await expect(panel.locator("dt", { hasText: "Согласован клиентом" })).toBeVisible();
    await settled(page, "ours-first-agreed");
    await expectNoViolations(page, "мы первыми: клиент согласовал");

    await markSigned(page);
  });
});
