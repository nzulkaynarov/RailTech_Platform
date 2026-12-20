import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// IMP-2E: заявка из импорта на компанию без клиента CRM. Пока CRM не ответила, строка «Заявок» и карточка говорят «клиент
// заводится в CRM» (а не «ждёт резолюции»); отказ CRM объяснён в карточке; после ответа — снова «ждёт резолюции». Ответ CRM
// подставляет служебный запрос мока (в боевой цепочке его создают события ERP и CRM). 1512 и 390.
const WAITING = "ЗВ-2026-120";

type CrmWait = "requested" | "conflict" | null;

async function crmAnswer(page: Page, crmWait: CrmWait): Promise<void> {
  await page.evaluate(
    async (body) => {
      await fetch("/api/v1/__mock/calc-crm-wait", { method: "PUT", body: JSON.stringify(body) });
    },
    { crm_wait: crmWait },
  );
}

/** Страница перезагружается (мок сбрасывается, кэш запросов — тоже), затем мок получает ответ CRM и открывается адрес. */
async function showAs(page: Page, crmWait: CrmWait, path: string): Promise<void> {
  await spaGoto(page, "/");
  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await crmAnswer(page, crmWait);
  await spaGoto(page, path);
}

async function expectNoPageScroll(page: Page, where: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - window.innerWidth",
  );
  expect(overflow, `горизонтальная прокрутка: ${where}`).toBeLessThanOrEqual(0);
}

test.describe("IMP-2E: заявка ждёт клиента CRM", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: «ждёт клиента в учёте», отказ с причиной, затем «ждёт резолюции»`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");

      await showAs(page, "requested", "/erp/requests");
      await expect(
        page.getByRole("link", { name: `Открыть расчёт по заявке ${WAITING}` }),
      ).toBeVisible();
      await expect(page.getByText("ждёт клиента в учёте").first()).toBeVisible();
      await expect(page.getByText("ждёт резолюции")).toHaveCount(0);
      await expectNoPageScroll(page, `list waiting ${String(width)}`);
      await expectNoViolations(page, `list waiting ${String(width)}`);
      await settledScreenshot(page, "imp2e-list-waiting-client");

      await spaGoto(page, `/erp/calc/${encodeURIComponent(WAITING)}`);
      const wait = page.getByTestId("request-card-wait");
      await expect(wait).toContainText("Клиент заводится в учёте клиентов.");
      await expectNoPageScroll(page, `card waiting ${String(width)}`);
      await expectNoViolations(page, `card waiting ${String(width)}`);
      await settledScreenshot(page, "imp2e-card-waiting-client");

      await showAs(page, "conflict", `/erp/calc/${encodeURIComponent(WAITING)}`);
      await expect(page.getByTestId("request-card-wait")).toContainText(
        "Клиент не заведён: найденный уже сопоставлен другой компании",
      );
      await expectNoViolations(page, `card conflict ${String(width)}`);
      await settledScreenshot(page, "imp2e-card-conflict");

      await showAs(page, null, "/erp/requests");
      await expect(page.getByText("ждёт резолюции").first()).toBeVisible();
      await expect(page.getByText("ждёт клиента в учёте")).toHaveCount(0);
      await expectNoViolations(page, `list resolved ${String(width)}`);
      await settledScreenshot(page, "imp2e-list-after-answer");

      await spaGoto(page, `/erp/calc/${encodeURIComponent(WAITING)}`);
      // WAY-1a: ждём резолюцию — блок «Сейчас ждём» называет, кто её накладывает; строки «Ждёт резолюции.» нет
      await expect(page.getByText(/Сейчас ждём: Резолюцию/)).toBeVisible();
      await expect(page.getByTestId("request-card-wait")).toHaveCount(0);
      await settledScreenshot(page, "imp2e-card-after-answer");
    });
  }
});
