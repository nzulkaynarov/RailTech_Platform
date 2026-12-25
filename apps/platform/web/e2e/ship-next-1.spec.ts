import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SHIP-NEXT-1 (WAY-OUT, RESPONSIBLE) на MSW, 1440, 1920 и 390 px, axe WCAG 2.1 AA: следующий шаг поставки — первой строкой
// «Исполнения», менеджеру — кого ждём, частичная отгрузка с трек-номерами, после доставки одна «Клиент принял».
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/ship-next-1), если он задан.
const WIDTHS = [1440, 1920, 390] as const;
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await execution(page).scrollIntoViewIfNeeded();
  await waitForMotionEnd(page);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

async function stockShot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await waitForMotionEnd(page);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

/** Отгружать рано: причина с именами, ни кнопки, ни полей отгрузки. */
async function blockedStock(page: Page, who: string): Promise<void> {
  const blocked = page.getByTestId("ship-blocked");
  await expect(blocked).toContainText(who);
  await expect(page.getByRole("button", { name: "Отгрузить", exact: true })).toHaveCount(0);
  await expect(page.getByRole("spinbutton")).toHaveCount(0);
  await expect(page.getByText("Трек-номер", { exact: true })).toHaveCount(0);
}

async function open(page: Page, email: string, width: number, partial = false): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 1600 : 1200 });
  if (partial) {
    await page.addInitScript(() => {
      window.localStorage.setItem("rt-pf-mock-goods-partial", "on");
    });
  }
  await loginAndWait(page, email);
  await spaGoto(page, PROJECT);
  await expect(execution(page)).toBeVisible();
}

const execution = (page: Page) =>
  page.locator(".ant-card", { has: page.getByRole("heading", { name: "Исполнение" }) });

async function check(page: Page, what: string): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await expectNoViolations(page, what);
}

async function save(page: Page, button: string, title: string): Promise<void> {
  await execution(page).getByRole("button", { name: button, exact: true }).click();
  const dialog = page.getByRole("dialog", { name: title });
  await dialog.getByRole("button", { name: "Сохранить" }).click();
  await expect(dialog).toHaveCount(0);
}

test.describe("SHIP-NEXT-1: что после отгрузки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`снабженец: в пути, доставлено, приёмка, ${String(width)} px`, async ({ page }) => {
      await open(page, "supply@demo.example", width);
      const next = execution(page).getByTestId("project-next-step");
      await expect(next).toContainText("отметить отправку «В пути»");
      await check(page, `проект, отгружено ${String(width)}`);
      await shot(page, "shipped");

      await save(page, "Отправлено, в пути", "Отправлено клиенту, в пути");
      await expect(next).toContainText("Товар в пути");
      await save(page, "Доставлено", "Доставлено клиенту");
      await expect(next).toContainText("клиент принимает поставку");
      await expect(execution(page)).not.toContainText("Если");
      await check(page, `проект, доставлено ${String(width)}`);
      await shot(page, "delivered");
    });

    test(`менеджер: кого ждём, ${String(width)} px`, async ({ page }) => {
      await open(page, "manager@demo.example", width);
      await expect(execution(page).getByTestId("project-marks-by")).toContainText("Ждём:");
      await check(page, `проект, менеджер ${String(width)}`);
      await shot(page, "manager");
    });

    test(`договор не подписан: ждём подписи, склад не отгружает, ${String(width)} px`, async ({
      page,
    }) => {
      await page.addInitScript(() => {
        window.localStorage.setItem("rt-pf-mock-contract-needed", "on");
      });
      await open(page, "supply@demo.example", width);
      await expect(execution(page).getByTestId("project-next-step")).toContainText(
        "после подписания договора",
      );
      await check(page, `проект, договор не подписан ${String(width)}`);
      await shot(page, "unsigned");

      await spaGoto(page, `/erp/stock?view=shipments&request=${encodeURIComponent("ЗВ-2026-097")}`);
      await blockedStock(page, "Подписанным договор отмечают:");
      await check(page, `склад, договор не подписан ${String(width)}`);
      await stockShot(page, "unsigned-stock");
    });

    test(`счёт не выставлен: склад называет, кто выставляет, ${String(width)} px`, async ({
      page,
    }) => {
      await page.addInitScript(() => {
        window.localStorage.setItem("rt-pf-mock-invoice-needed", "on");
      });
      await open(page, "supply@demo.example", width);
      await expect(execution(page).getByTestId("project-next-step")).toContainText(
        "Счёт выставляют:",
      );
      await check(page, `проект, счёт не выставлен ${String(width)}`);
      await shot(page, "no-invoice");

      await spaGoto(page, `/erp/stock?view=shipments&request=${encodeURIComponent("ЗВ-2026-097")}`);
      await blockedStock(page, "Счёт выставляют:");
      await check(page, `склад, счёт не выставлен ${String(width)}`);
      await stockShot(page, "no-invoice-stock");
    });

    test(`частичная отгрузка с двумя трек-номерами, ${String(width)} px`, async ({ page }) => {
      await open(page, "supply@demo.example", width, true);
      await expect(execution(page)).toContainText("отгружено");
      await expect(execution(page)).toContainText("TRK-2026-118, TRK-2026-131");
      await check(page, `проект, частичная отгрузка ${String(width)}`);
      await shot(page, "partial");
    });
  }
});
