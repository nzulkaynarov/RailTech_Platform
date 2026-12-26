import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ZONE-EXEC-1 (на MSW): свободная зона расчёта получает исполнителя кнопкой — «Взять расчёт» в расчёте и в «Задачах»,
// «Назначить исполнителя» выбором из людей, названных сервером. axe 0 и снимки 1440 и 390
// (`E2E_SCREENSHOT_DIR=docs/screens/zone-exec-1`; другие ширины — `E2E_WIDTHS`).
const WIDTHS = (process.env["E2E_WIDTHS"] ?? "1440,390").split(",").map(Number);
const NUMBER = "ЗВ-2026-097";

test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

async function shot(page: Page, name: string, width: number): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.mouse.move(0, 0);
  await waitForMotionEnd(page);
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

/** Между кнопками первой зоны и фразой второй — не меньше 12 px (внутри зоны — 8). */
async function expectZonesApart(page: Page): Promise<void> {
  const buttons = page.getByRole("button", {
    name: /(Взять расчёт|Назначить исполнителя): Товары/,
  });
  const next = page.getByText(/^Услуги: исполнитель не назначен/);
  await expect(buttons).toHaveCount(2);
  await expect(next).toBeVisible();
  await next.scrollIntoViewIfNeeded();
  await waitForMotionEnd(page);
  const boxes = await Promise.all((await buttons.all()).map((b) => b.boundingBox()));
  const bottom = Math.max(...boxes.map((box) => (box ? box.y + box.height : Infinity)));
  const top = (await next.boundingBox())?.y ?? 0;
  expect(top - bottom).toBeGreaterThanOrEqual(12);
}

async function openSheet(page: Page, width: number, email: string): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
  await page.addInitScript(`window.localStorage.setItem("rt-pf-mock-free-services", "1");`);
  await loginAndWait(page, email);
  await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
  await expect(
    page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
  ).toBeVisible();
}

for (const width of WIDTHS) {
  test(`держатель права зоны берёт расчёт, ${String(width)} px`, async ({ page }) => {
    await openSheet(page, width, "engineer@demo.example");
    const take = page.getByRole("button", { name: "Взять расчёт: Услуги" });
    await expect(take).toBeVisible();
    await shot(page, "sheet-take", width);
    await expectNoViolations(page, "расчёт: взять свободную зону");
    await take.click();
    await expect(page.getByText("Расчёт ваш: Услуги.")).toBeVisible();
    await expect(take).toHaveCount(0);
    await shot(page, "sheet-taken", width);
  });

  test(`тот, кто назначает, выбирает исполнителя, ${String(width)} px`, async ({ page }) => {
    await openSheet(page, width, "supply@demo.example");
    const assign = page.getByRole("button", { name: "Назначить исполнителя: Услуги" });
    await expect(assign).toBeVisible();
    await shot(page, "sheet-assigner", width);
    await assign.click();
    const form = page.getByRole("region", { name: "Исполнитель расчёта: Услуги" });
    await form.getByRole("combobox", { name: "Сотрудник" }).click();
    await page.getByTitle("Демо Инженеров").click();
    await shot(page, "sheet-assign-form", width);
    await expectNoViolations(page, "расчёт: выбор исполнителя");
    await form.getByRole("button", { name: "Назначить", exact: true }).click();
    await expect(page.getByText("Исполнитель назначен: Демо Инженеров.")).toBeVisible();
    await expect(assign).toHaveCount(0);
  });

  test(`отказ по праву: «Назначить» неактивна и сказано почему, ${String(width)} px`, async ({
    page,
  }) => {
    await page.addInitScript(`window.localStorage.setItem("rt-pf-mock-candidates-refused", "1");`);
    await openSheet(page, width, "supply@demo.example");
    await page.getByRole("button", { name: "Назначить исполнителя: Услуги" }).click();
    const form = page.getByRole("region", { name: "Исполнитель расчёта: Услуги" });
    await expect(form.getByRole("alert")).toBeVisible();
    await expect(form.getByRole("button", { name: "Назначить", exact: true })).toBeDisabled();
    await shot(page, "sheet-assign-refused", width);
    await expectNoViolations(page, "расчёт: отказ назначать");
  });

  test(`директор в «Задачах»: кнопки нет, строка говорит, где взять, ${String(width)} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "director@demo.example");
    const row = page
      .getByRole("region", { name: "Что ждёт вас" })
      .getByRole("listitem")
      .filter({ hasText: "ЗВ-2026-193" });
    await expect(row).toContainText("взять расчёт можно в самом расчёте");
    await expect(row.getByRole("button", { name: /Взять расчёт/ })).toHaveCount(0);
    await row.scrollIntoViewIfNeeded();
    await shot(page, "queue-director", width);
    await expectNoViolations(page, "задачи директора: свободная зона");
  });

  test(`оба права и без прав, ${String(width)} px`, async ({ page }) => {
    await openSheet(page, width, "all@demo.example");
    await expect(page.getByRole("button", { name: "Взять расчёт: Услуги" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Назначить исполнителя: Услуги" })).toBeVisible();
    await shot(page, "sheet-both", width);
  });

  test(`ответственный без прав видит имена, ${String(width)} px`, async ({ page }) => {
    await openSheet(page, width, "manager@demo.example");
    await expect(page.getByText(/Услуги: исполнитель не назначен\. Взять могут:/)).toBeVisible();
    await expect(page.getByRole("button", { name: /Взять расчёт|Назначить/ })).toHaveCount(0);
    await shot(page, "sheet-lead", width);
    await expectNoViolations(page, "расчёт: свободная зона у ответственного");
  });

  test(`«Задачи»: взять расчёт из строки, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "engineer@demo.example");
    const row = page
      .getByRole("region", { name: "Что ждёт вас" })
      .getByRole("listitem")
      .filter({ hasText: "ЗВ-2026-193" });
    const take = row.getByRole("button", { name: /Взять расчёт/ });
    await expect(take).toBeVisible();
    await row.scrollIntoViewIfNeeded();
    await shot(page, "queue-take", width);
    await expectNoViolations(page, "задачи: взять расчёт");
    await take.click();
    await expect(page).toHaveURL(/\/erp\/calc\//);
    await expect(page.getByText("Расчёт ваш", { exact: true })).toBeVisible();
  });

  test(`окно «Задание»: свободная зона названа и берётся там же, ${String(width)} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.addInitScript(`window.localStorage.setItem("rt-pf-mock-free-services", "1");`);
    await loginAndWait(page, "engineer@demo.example");
    await spaGoto(page, `/erp/requests?request=${encodeURIComponent(NUMBER)}&panel=open&tab=task`);
    const take = page.getByRole("button", { name: "Взять расчёт: Услуги" });
    await expect(take).toBeVisible();
    await shot(page, "panel-take", width);
    await expectNoViolations(page, "задание заявки: свободная зона");
    await take.click();
    await expect(page.getByText("Расчёт ваш: Услуги.")).toBeVisible();
    await expect(take).toHaveCount(0);
  });

  test(`обе зоны свободны: группы не слипаются в расчёте и в «Задании», ${String(width)} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.addInitScript(`window.localStorage.setItem("rt-pf-mock-calc-bare", "1");`);
    await loginAndWait(page, "all@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
    await expectZonesApart(page);
    await shot(page, "sheet-both-free", width);
    await expectNoViolations(page, "расчёт: обе зоны свободны");
    await spaGoto(page, `/erp/requests?request=${encodeURIComponent(NUMBER)}&panel=open&tab=task`);
    await expectZonesApart(page);
    await shot(page, "panel-both-free", width);
    await expectNoViolations(page, "задание заявки: обе зоны свободны");
  });
}
