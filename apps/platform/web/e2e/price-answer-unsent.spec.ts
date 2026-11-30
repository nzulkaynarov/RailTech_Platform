import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption, chooseOrAddAddressee } from "./support/fields";

// Запрос цены: письмо не ушло, а партнёр ответил по телефону — снабженец вносит ответ. Сообщение после отправки одно и
// честное (в очереди почты), в журнале — «Не отправлен» с причиной, затем «Ответ получен». 1512 и 390 px, axe 0 нарушений.
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/pranswer).
const CALC = "ЗВ-2026-097";
const PARTNER = "ООО «Вымышленная Сталь»";
const WIDTHS = [1512, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await waitForMotionEnd(page);
  // панель задания на 1512 закрывает метку строки журнала: на снимке её нет
  const hide = page.getByRole("button", { name: "Скрыть панель" });
  if (await hide.isVisible()) {
    await hide.click();
    await waitForMotionEnd(page);
  }
  await page.getByRole("list", { name: "Запросы цены у партнёров" }).scrollIntoViewIfNeeded();
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

test.describe("Запрос цены: ответ партнёра при неотправленном письме", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`ответ вносится, пока письмо не отправлено, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent(CALC)}`);
      await page.getByRole("button", { name: "Запросить цену у партнёра" }).click();
      const request = page.getByRole("region", { name: `Запросить цену у партнёра · ${CALC}` });
      await chooseOrAddAddressee(page, PARTNER, "Партнёр");
      await request.getByLabel("Комментарий партнёру").fill("[mail-down]");
      await request.getByRole("button", { name: "Отправить запрос" }).click();
      await expect(
        page.getByText("Запрос цены создан. Итог письма — в журнале запросов."),
      ).toBeVisible();

      const journal = page.getByRole("list", { name: "Запросы цены у партнёров" });
      await expect(journal.getByText("Не отправлен", { exact: true })).toBeVisible();
      await expect(journal.getByText(/не отправлено — почта не настроена/)).toBeVisible();
      await journal.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `письмо не ушло ${String(width)}`);
      await shot(page, "1-unsent-answer-button");

      await journal.getByRole("button", { name: `Внести ответ партнёра «${PARTNER}»` }).click();
      const form = page.getByRole("dialog", { name: `Ответ партнёра · ${PARTNER}` });
      await form.getByRole("checkbox", { name: "Нет предложения" }).first().check();
      await chooseOption(form.getByLabel("Как пришло"), "Звонок");
      await form.getByLabel("От кого").fill("Отдел продаж завода");
      await form.scrollIntoViewIfNeeded();
      await shot(page, "2-answer-form");
      await form.getByRole("button", { name: "Сохранить ответ" }).click();
      await expect(journal.getByText("Ответ получен", { exact: true })).toBeVisible();
      await expect(journal.getByText("Не отправлен", { exact: true })).toBeHidden();
      // письмо так и не ушло: строка со сбоем остаётся и после ответа, ссылки партнёра в Кабинете нет
      await expect(journal.getByText(/не отправлено — почта не настроена/)).toBeVisible();
      await expect(journal.getByText(/Ссылка партнёра в Кабинете/)).toBeHidden();
      // кто внёс, как пришло, от кого и когда
      await expect(journal.getByText(/Внёс .*Звонок.*Отдел продаж завода/)).toBeVisible();
      await expectNoViolations(page, `ответ внесён ${String(width)}`);
      await shot(page, "3-answered");
    });
  }
});
