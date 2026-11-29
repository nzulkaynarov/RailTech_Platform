import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// КОЛОКОЛ-2: «письмо не доставлено» уходит из «Требуют действия», когда причина снята (ERP снимает строку, в моках —
// `__rtMockCloseNotifications`); страница поручения письма без резолюции не говорит «поручение исполнено».
const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

async function shot(page: Page, name: string, width: number): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png` });
}

// Кто получает строку «не доставлено»: заказ — снабженец, акт и счёт — менеджер сделки, договор — директор.
const FAILURES = [
  {
    who: "supply@demo.example",
    shot: "bell-order-mail",
    number: "ЗП-2026/009",
    title: "Письмо с заказом ЗП-2026/009 не доставлено",
    path: "/erp/stock/ЗП-2026%2F009",
  },
  {
    who: "manager@demo.example",
    shot: "bell-act-mail",
    number: "АКТ-2026/014",
    title: "Письмо с актом АКТ-2026/014 не доставлено",
    path: "/erp/finance/acts",
  },
  {
    who: "director@demo.example",
    shot: "bell-invoice-mail",
    number: "СЧ-2026/031",
    title: "Письмо со счётом СЧ-2026/031 не доставлено",
    path: "/erp/finance/invoices",
  },
] as const;

test.describe("КОЛОКОЛ-2", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const { width, height } of SIZES) {
    // Страница поручения берёт состояние письма из того же права и статуса, что очередь и колокольчик.
    test(`письмо без резолюции, директор: форма резолюции на странице поручения, ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/eds/tasks/ВХ-108%2F26");
      await expect(page.getByText("Ждёт резолюции").first()).toBeVisible();
      await expect(page.getByRole("button", { name: "Наложить резолюцию" })).toBeVisible();
      await expect(page.getByText("Действий от вас по этому письму не ждут")).toHaveCount(0);
      await shot(page, "task-awaiting-resolution", width);
      await expectNoViolations(page, `поручение без резолюции, директор ${String(width)}`);
    });

    test(`письмо без резолюции, менеджер: сказано, у кого письмо, кнопки нет, ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/eds/tasks/ВХ-108%2F26");
      await expect(page.getByText(/Письмо ждёт резолюции у: /)).toBeVisible();
      await expect(page.getByRole("button", { name: "Наложить резолюцию" })).toHaveCount(0);
      await expect(page.getByText("Действий от вас по этому письму не ждут")).toHaveCount(0);
      await shot(page, "task-awaiting-resolution-observer", width);
      await expectNoViolations(page, `поручение без резолюции, менеджер ${String(width)}`);
    });

    for (const f of FAILURES) {
      // Закрытие со стороны ERP (передан заказ, подписан акт, оплачен счёт) проверено тестами ERP; здесь — что видит
      // сотрудник: строка есть, причина снята — строка ушла из «Требуют действия».
      test(`«не доставлено» по ${f.number} уходит, когда причина снята (${f.who}), ${String(width)}`, async ({
        page,
      }) => {
        await page.setViewportSize({ width, height });
        await loginAndWait(page, f.who);
        await expect
          .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
          .toBeGreaterThan(0);
        await page.evaluate(
          `window.__rtMockPushNotification?.(${JSON.stringify({
            tab: "decisions",
            needs_action: true,
            title: f.title,
            subtitle: "почта не настроена",
            object: { kind: "integration", number: f.number, path: f.path },
          })})`,
        );
        await page.getByRole("button", { name: /^Центр уведомлений/ }).click();
        const center = page.getByRole("dialog", { name: "Центр уведомлений" });
        await expect(center.getByRole("link", { name: /не доставлено/ })).toBeVisible();
        await shot(page, `${f.shot}-before`, width);
        await page.keyboard.press("Escape");
        await page.evaluate(`window.__rtMockCloseNotifications?.(${JSON.stringify(f.number)})`);
        await page.getByRole("button", { name: /^Центр уведомлений/ }).click();
        const after = page.getByRole("dialog", { name: "Центр уведомлений" });
        await after
          .getByText(/^Требуют действия/)
          .last()
          .click();
        await expect(after.getByRole("link", { name: /не доставлено/ })).toHaveCount(0);
        await shot(page, `${f.shot}-after`, width);
      });
    }
  }
});
