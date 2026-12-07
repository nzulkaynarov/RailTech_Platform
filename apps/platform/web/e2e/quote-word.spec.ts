import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// LIST 80, остаток: расчёт и крошки КП говорят тем же словом, что реестр и карточка КП (на MSW). Снимки 1440 и 390 для PR
// (`E2E_SCREENSHOT_DIR=docs/screens/row80rest`), axe 0.
const WIDTHS = [1440, 390] as const;
const SENT = "ЗВ-2026-084"; // КП отправлено клиенту
const ACCEPTED = "ЗВ-2026-079"; // клиент принял КП

async function shot(page: Page, name: string, width: number): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.mouse.move(0, 0);
  await waitForMotionEnd(page);
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png` });
}

async function openCalc(page: Page, number: string, requestNumber = number): Promise<void> {
  await spaGoto(page, `/erp/calc/${encodeURIComponent(number)}`);
  await expect(
    page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${requestNumber}` }),
  ).toBeVisible();
}

for (const width of WIDTHS) {
  test(`расчёт: после отправки и принятия КП слово то же, что в реестре, ${String(width)} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "universal@demo.example");

    await openCalc(page, SENT);
    await expect(page.getByText("Отправлено клиенту", { exact: true })).toBeVisible();
    await expect(page.getByText("КП: Отправлено клиенту. Расчёт закрыт для правки.")).toBeVisible();
    await expect(page.getByText(/КП одобрено/)).toHaveCount(0);
    await shot(page, "calc-sent", width);
    await expectNoViolations(page, "расчёт: КП отправлено клиенту");

    await openCalc(page, ACCEPTED, "RQ-2026-079");
    await expect(page.getByText("Принято клиентом", { exact: true })).toBeVisible();
    await expect(page.getByText(/КП одобрено/)).toHaveCount(0);
    await shot(page, "calc-accepted", width);
    await expectNoViolations(page, "расчёт: клиент принял КП");
  });

  test(`карточка КП у директора: крошка без старого имени меню, ${String(width)} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/115" })).toBeVisible();
    const crumbs = page.getByRole("navigation", { name: "Хлебные крошки" });
    // на телефоне крошки свёрнуты до последнего звена — слово раздела проверяем на десктопе
    if (width > 390) await expect(crumbs.getByText("КП", { exact: true })).toBeVisible();
    await expect(crumbs.getByText("КП на одобрение")).toHaveCount(0);
    await shot(page, "quote-crumbs", width);
    await expectNoViolations(page, "карточка КП: крошки");
  });
}
