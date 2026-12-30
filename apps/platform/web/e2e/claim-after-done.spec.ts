import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { chooseOption } from "./support/fields";

// CLAIM-LATE-1 на MSW, 1280 / 1512 / 1920 / 390 px, axe WCAG 2.1 AA: по выполненному проекту сотрудник записывает претензию
// клиента; проект остаётся выполненным, претензия — строка «Задач». Снимки — в E2E_SCREENSHOT_DIR, если он задан.
const SIZES = [
  { width: 1280, height: 800 },
  { width: 1512, height: 982 },
  { width: 1920, height: 1080 },
  { width: 390, height: 844 },
];
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

async function check(page: Page, name: string): Promise<void> {
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    name,
  ).toEqual([]);
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
    `${name}: no horizontal scroll`,
  ).toBeLessThanOrEqual(0);
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  const width = String(page.viewportSize()?.width ?? 0);
  if (dir) await page.screenshot({ path: `${dir}/${name}-${width}.png` });
}

test.describe("CLAIM-LATE-1: претензия по выполненному проекту", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const size of SIZES) {
    test(`претензия после завершения, ${String(size.width)} px`, async ({ page }) => {
      await page.setViewportSize(size);
      await page.addInitScript(() => {
        window.localStorage.setItem("rt-pf-mock-project-done", "97");
        window.localStorage.setItem("rt-pf-mock-queue-claim", "on");
      });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, PROJECT);
      const card = page.locator(".ant-card", {
        has: page.getByRole("heading", { name: "Исполнение" }),
      });
      await expect(
        page.getByText("Проект выполнен: акт принят, все счета оплачены."),
      ).toBeVisible();
      await card.getByRole("button", { name: "Доставлено" }).click();
      const delivered = page.getByRole("dialog", { name: "Доставлено клиенту" });
      await delivered.getByRole("button", { name: "Сохранить" }).click();
      await expect(delivered).toHaveCount(0);

      const first = "Светофор постоянного света";
      await card.getByRole("button", { name: `Претензия клиента: ${first}` }).click();
      const claim = page.getByRole("dialog", { name: "Претензия клиента" });
      await chooseOption(claim.getByLabel("Как клиент сообщил"), "телефон");
      await claim.getByLabel("Кто со стороны клиента").fill("Каримов А.");
      await claim.getByLabel("Что не так").fill("Два светофора с трещиной");
      await claim.getByRole("button", { name: "Сохранить" }).click();
      await expect(claim).toHaveCount(0);

      await expect(card.getByText("Претензия: Два светофора с трещиной")).toBeVisible();
      // CLAIM-LATE-3: the claim is the main action of the block, «Клиент принял» is not
      await expect(card.getByRole("button", { name: `Закрыть претензию: ${first}` })).toHaveClass(
        /ant-btn-primary/,
      );
      await expect(
        card.getByRole("button", { name: "Клиент принял", exact: true }),
      ).not.toHaveClass(/ant-btn-primary/);
      // WAY-OUT: the completed project says the claim is still open
      await expect(page.getByText(/Осталась открытая претензия клиента/)).toBeVisible();
      await check(page, "claim-late-project-top");
      await card.getByRole("region", { name: "Строки поставки" }).scrollIntoViewIfNeeded();
      await check(page, "claim-late-project");

      await spaGoto(page, "/dashboard/queue");
      await expect(page.getByText("Разобрать претензию по ПР-2026-097")).toBeVisible();
      await check(page, "claim-late-tasks");
    });

    test(`претензия клиента из кабинета на карточке, ${String(size.width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await page.addInitScript(() => {
        window.localStorage.setItem("rt-pf-mock-project-done", "97");
        window.localStorage.setItem("rt-pf-mock-client-claim", "on");
      });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, PROJECT);
      const lines = page.getByRole("region", { name: "Строки поставки" });
      await expect(lines.getByText(/Претензия: Два светофора пришли с трещиной/)).toBeVisible();
      await expect(lines.getByText(/Подал клиент в кабинете/)).toBeVisible();
      await lines.scrollIntoViewIfNeeded();
      await check(page, "claim-by-client");
    });
  }
});
