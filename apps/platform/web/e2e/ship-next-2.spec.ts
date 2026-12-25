import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SHIP-NEXT-2 (WAY-OUT, RESPONSIBLE) на MSW, 1440, 1920 и 390 px, axe WCAG 2.1 AA: находки прохода отгрузки на стенде —
// глагол кнопки в «Задачах», следующий шаг после доставки и при черновике счёта, договор раньше счёта, частичная отгрузка,
// окно отметки без чужих накладных и после отказа, принятый заказ без счёта. Снимки — в E2E_SCREENSHOT_DIR
// (docs/screens/ship-next-2), если он задан.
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
const next = (page: Page) => execution(page).getByTestId("project-next-step");

test.describe("SHIP-NEXT-2: находки прохода отгрузки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    const px = `${String(width)} px`;

    test(`«Задачи»: кнопка называет своё действие, ${px}`, async ({ page }) => {
      await open(page, width, { email: "supply@demo.example", path: "/", flags: ["queue-marks"] });
      await expect(page.getByRole("link", { name: /^Отметить «В пути»:/ })).toBeVisible();
      await expect(page.getByRole("link", { name: /^Отметить поставку:/ })).toBeVisible();
      await expect(page.getByRole("link", { name: /^Отгрузить: Отметить/ })).toHaveCount(0);
      // на телефоне список прокручивается внутри страницы: снимок — с изменёнными кнопками
      await page.getByRole("link", { name: /^Отметить поставку:/ }).scrollIntoViewIfNeeded();
      // на телефоне список прокручивается внутри страницы: снимок — с изменёнными кнопками
      await page.getByRole("link", { name: /^Отметить поставку:/ }).scrollIntoViewIfNeeded();
      await check(page, "tasks");
    });

    test(`частичная отгрузка: статус, перевозчик и накладные, ${px}`, async ({ page }) => {
      await open(page, width, {
        email: "supply@demo.example",
        path: PROJECT,
        flags: ["goods-partial"],
      });
      await expect(next(page)).toContainText("Часть товара уже отгружена");
      await expect(execution(page)).toContainText("Отгружено частично");
      await expect(execution(page)).toContainText("Демо-Логистика");
      await execution(page).scrollIntoViewIfNeeded();
      await check(page, "partial");
    });

    test(`после доставки: следующий шаг и кто его делает, ${px}`, async ({ page }) => {
      await open(page, width, {
        email: "manager@demo.example",
        path: PROJECT,
        flags: ["goods-delivered"],
      });
      await expect(next(page)).toContainText("клиент принимает поставку");
      await expect(next(page)).toContainText("Ждём: приёмку клиентом. Приёмку со слов клиента");
      await execution(page).scrollIntoViewIfNeeded();
      await check(page, "delivered");
    });

    test(`нет ни договора, ни счёта: называется договор, ${px}`, async ({ page }) => {
      await open(page, width, {
        email: "supply@demo.example",
        path: PROJECT,
        flags: ["contract-needed", "invoice-needed"],
      });
      await expect(next(page)).toContainText("после подписания договора");
      await expect(next(page)).not.toContainText("после выставления счёта");
      await execution(page).scrollIntoViewIfNeeded();
      await check(page, "contract-first");
    });

    test(`черновик счёта: шаг ведёт на него, ${px}`, async ({ page }) => {
      await open(page, width, {
        email: "all@demo.example",
        path: PROJECT,
        flags: ["invoice-needed"],
      });
      await expect(next(page).getByRole("link", { name: /^Открыть черновик / })).toBeVisible();
      // тихая ссылка начинается там же, где текст блока документов
      const another = page.getByRole("button", { name: "Выставить ещё один счёт…" });
      const edge = await another.locator("xpath=ancestor::li[1]").evaluate((row) => {
        const style = getComputedStyle(row);
        return row.getBoundingClientRect().left + parseFloat(style.paddingLeft);
      });
      const label = await another.locator("span").first().boundingBox();
      expect(Math.abs((label?.x ?? 0) - edge)).toBeLessThanOrEqual(1);
      await execution(page).scrollIntoViewIfNeeded();
      await check(page, "draft-invoice");
    });

    test(`окно отметки: записанная накладная не спрашивается, после отказа одна подсказка, ${px}`, async ({
      page,
    }) => {
      await open(page, width, {
        email: "supply@demo.example",
        path: `${PROJECT}?mark=in_transit`,
      });
      const dialog = page.getByRole("dialog", { name: "Отправлено клиенту, в пути" });
      await expect(dialog.getByTestId("project-mark-waybills")).toContainText("TRK-4471");
      await check(page, "mark-window");
      await page.evaluate(() => {
        window.localStorage.setItem("rt-pf-mock-delivery-stale", "on");
      });
      await dialog.getByRole("button", { name: "Сохранить" }).click();
      await expect(dialog).toContainText("Закройте окно");
      await expect(dialog).not.toContainText("Обновите страницу");
      await check(page, "mark-stale");
    });

    test(`принятый заказ без счёта: кто выставляет и дорога в проект, ${px}`, async ({ page }) => {
      await open(page, width, {
        email: "supply@demo.example",
        path: ORDER,
        flags: ["order-unbilled"],
      });
      const note = page.getByTestId("order-ready-to-ship");
      await expect(note).toContainText("Нужен счёт клиенту");
      await expect(note.getByRole("link", { name: /^Открыть проект / })).toBeVisible();
      await check(page, "order-unbilled");
    });
  }
});
