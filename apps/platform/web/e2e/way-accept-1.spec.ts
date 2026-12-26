import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// WAY-ACCEPT-1 (WAY-OUT) на MSW, 1440, 1920 и 390 px, axe WCAG 2.1 AA: приёмка поставки клиентом — отказ второму окну,
// решение клиента в истории проекта, «Задачи» с несколькими накладными и принятый заказ до подписи договора. Снимки —
// в E2E_SCREENSHOT_DIR (docs/screens/way-accept-1), если он задан.
const WIDTHS = [1440, 1920, 390] as const;
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;
const ORDER = `/erp/stock/${encodeURIComponent(`ЗП-${String(new Date().getFullYear())}-029`)}`;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await waitForMotionEnd(page);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

async function check(page: Page, name: string): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await expectNoViolations(page, `${name} ${String(page.viewportSize()?.width ?? 0)}`);
  await shot(page, name);
}

async function open(
  page: Page,
  width: number,
  { email, path, flags = [] }: { email: string; path: string; flags?: string[] },
): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 1600 : 1200 });
  await page.addInitScript((names) => {
    for (const name of names) window.localStorage.setItem(`rt-pf-mock-${name}`, "on");
  }, flags);
  await loginAndWait(page, email);
  await spaGoto(page, path);
}

const execution = (page: Page) =>
  page.locator(".ant-card", { has: page.getByRole("heading", { name: "Исполнение" }) });

async function acceptWindow(page: Page) {
  await execution(page).getByRole("button", { name: "Клиент принял" }).click();
  const dialog = page.getByRole("dialog", { name: "Клиент принял поставку" });
  await dialog.getByLabel("Как клиент сообщил").click();
  await page.getByTitle("телефон").click();
  await dialog.getByLabel("Кто со стороны клиента").fill("Каримов А.");
  return dialog;
}

/** Доставку отмечает сам сценарий: решение клиента записывается по настоящему состоянию проекта. */
async function markDelivered(page: Page): Promise<void> {
  await execution(page).getByRole("button", { name: "Доставлено", exact: true }).click();
  await page
    .getByRole("dialog", { name: "Доставлено клиенту" })
    .getByRole("button", { name: "Сохранить" })
    .click();
}

test.describe("WAY-ACCEPT-1: приёмка поставки клиентом", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    const px = `${String(width)} px`;

    test(`второе окно «Клиент принял»: кто уже принял и одна подсказка, ${px}`, async ({
      page,
    }) => {
      await open(page, width, { email: "supply@demo.example", path: PROJECT });
      await markDelivered(page);
      const dialog = await acceptWindow(page);
      await page.evaluate(() => {
        window.localStorage.setItem("rt-pf-mock-accept-stale", "on");
      });
      await dialog.getByRole("button", { name: "Сохранить" }).click();
      await expect(dialog).toContainText("Клиент уже принял это в Кабинете: Азамат Тестов.");
      await expect(dialog).toContainText("Закройте окно");
      await expect(dialog.getByRole("button", { name: "Сохранить" })).toBeDisabled();
      // карточка под окном перечитана: принимать больше нечего
      await expect(
        execution(page).getByRole("button", { name: "Клиент принял", includeHidden: true }),
      ).toHaveCount(0);
      await check(page, "accept-stale");
    });

    test(`история проекта: решение клиента по позиции и чьими словами, ${px}`, async ({ page }) => {
      await open(page, width, { email: "supply@demo.example", path: PROJECT });
      await markDelivered(page);
      const dialog = await acceptWindow(page);
      await dialog.getByRole("button", { name: "Сохранить" }).click();
      await expect(dialog).toBeHidden();
      // на телефоне боковое окно открывает кнопка в шапке
      if (width === 390) await page.getByTestId("panel-toggle").click();
      const side = page.locator("#pf-context-panel");
      await side.getByRole("tab", { name: "История" }).click();
      await expect(side.getByRole("list", { name: "История проекта" })).toContainText(
        "Позиция принята клиентом:",
      );
      await check(page, "history");
    });

    test(`«Задачи»: несколько отгрузок названы числом, ${px}`, async ({ page }) => {
      await open(page, width, { email: "supply@demo.example", path: "/", flags: ["queue-marks"] });
      const link = page.getByRole("link", { name: /^Отметить поставку:/ });
      // на телефоне список прокручивается внутри страницы: снимок — с этой строкой
      await link.scrollIntoViewIfNeeded();
      await expect(page.getByText("отгрузок: 4").first()).toBeVisible();
      await check(page, "tasks");
    });

    test(`принятый заказ до подписи договора: почему рано и кто подписывает, ${px}`, async ({
      page,
    }) => {
      await open(page, width, {
        email: "supply@demo.example",
        path: ORDER,
        flags: ["order-uncontracted"],
      });
      await page.getByRole("button", { name: "Принять товар" }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Принять" }).click();
      await expect(page.getByText("Товар принят", { exact: true })).toBeVisible();
      const note = page.getByTestId("order-ready-to-ship");
      await expect(note).toContainText("Отгрузка — после подписания договора");
      await expect(note).toContainText("Подписанным договор отмечают:");
      await expect(note.getByRole("link", { name: /^Открыть проект / })).toBeVisible();
      await check(page, "order-uncontracted");
    });
  }
});
