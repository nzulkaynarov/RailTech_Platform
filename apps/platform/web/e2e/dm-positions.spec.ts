import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// DM-POSITIONS-1 на MSW: «Справочники → Должности» — список, очередь «Не из справочника»: администратор добавляет текст в справочник
// и привязывает другой к существующей должности; в карточке сотрудника должность — выбор из списка.
// axe 0 и снимки 1440 и 390 (`E2E_SCREENSHOT_DIR` → docs/screens/dm-positions/).
const WIDTHS = [1440, 390] as const;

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

async function noHorizontalScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - document.documentElement.clientWidth",
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

async function shoot(page: Page, name: string, prepare?: () => Promise<void>): Promise<void> {
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    if (prepare) await prepare();
    await expectNoViolations(page, `${name} ${String(width)}`);
    if (width === 390) await noHorizontalScroll(page);
    await settledScreenshot(page, name);
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

test.describe("DM-POSITIONS · должности сотрудников", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("администратор разбирает очередь «Не из справочника» и выбирает должность в карточке", async ({
    page,
  }) => {
    await loginAndWait(page, "admin@demo.example");
    await page.goto("/admin/dictionaries?list=doc%3Astaff-positions");
    await expect(page.getByRole("heading", { level: 1, name: "Справочники" })).toBeVisible();
    await expect(page.getByText("Менеджер по продажам", { exact: true }).first()).toBeVisible();
    const queue = page.getByTestId("unlisted-positions");
    await expect(queue.getByText("Не из справочника")).toBeVisible();
    await shoot(page, "positions-queue", async () => {
      await queue.scrollIntoViewIfNeeded();
    });

    // «Добавить в справочник»: создаёт должность и привязывает всех с этим текстом
    // Текст, совпавший с названием должности, получает «Это: …» вместо «Добавить в справочник»
    await expect(queue.getByRole("button", { name: /^Это: / }).first()).toBeVisible();
    const first = queue
      .getByRole("row")
      .filter({ has: page.getByRole("button", { name: "Добавить в справочник" }) })
      .first();
    const text = (await first.getByRole("cell").first().innerText()).trim();
    await first.getByRole("button", { name: "Добавить в справочник" }).click();
    await expect(page.getByText(/Привязано сотрудников: \d+/)).toBeVisible();
    await expect(queue.getByRole("cell", { name: text, exact: true })).toHaveCount(0);
    await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 10_000 });
    await shoot(page, "positions-added");

    // Карточка сотрудника: должность — выбор из списка, не поле ввода
    await spaGoto(page, "/admin/org/u-demo-manager");
    await page.getByRole("button", { name: "Изменить должность" }).click();
    await expect(page.getByLabel("Должность")).toHaveAttribute("role", "combobox");
    await shoot(page, "positions-card", async () => {
      await page.getByLabel("Должность").scrollIntoViewIfNeeded();
    });
  });
});
