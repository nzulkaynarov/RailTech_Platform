import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOrAddAddressee } from "./support/fields";

// СНАБ-1: «Создать заказ на дефицит заявки» с партнёром, которого заказ не принял, говорит причину словами и держит её на
// экране; отправленный заказ, чьё письмо не ушло, называется «Не отправлен» с причиной и «Отправить повторно».
// Снимки 1512 и 390 и axe — E2E_SCREENSHOT_DIR.
const LONG_PARTNER =
  "Northern Industrial Components and Mechanical Equipment — Regional Supply Partner (Central Asia) LLC";
const REFUSAL = "Компания в архиве.";
const STATE_KEY = "rt-pf-mock-stock-v1";

for (const width of [1512, 390] as const) {
  test(`заказ на дефицит: отказ по партнёру словами; письмо не ушло — «Не отправлен» (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
    await loginAndWait(page, "all@demo.example");
    // как человек: строка «Заказать недостающее по проекту» в «Моих задачах»
    await page.getByRole("link", { name: /Заказать недостающее по ПР-2026-099/ }).click();
    const main = page.getByRole("main");
    await expect(
      main.getByRole("heading", { level: 1, name: "Новый заказ партнёру" }),
    ).toBeVisible();

    // отказ: партнёр из списка («поставщик · изготовитель»), которого заказ не принимает
    await chooseOrAddAddressee(page, LONG_PARTNER, "Партнёр");
    await main.getByRole("button", { name: "Создать черновик" }).click();
    await expect(main.getByText(REFUSAL)).toBeVisible();
    await settledScreenshot(page, `snab1-create-refused-${String(width)}`);
    await expectNoViolations(page, `заказ на дефицит, отказ, ${String(width)}`);

    // другой партнёр — отказ уходит, заказ создаётся
    await chooseOrAddAddressee(page, "ООО «Вымышленная Сталь»", "Партнёр");
    await expect(main.getByText(REFUSAL)).toBeHidden();
    await main.getByRole("textbox", { name: "Номер заявки или проекта" }).fill("ЗВ-2026-097");
    await main.getByRole("button", { name: "Создать черновик" }).click();
    await expect(page.getByRole("heading", { level: 1, name: /^Заказ партнёру / })).toBeVisible();

    // 13 строк с длинными названиями, заказ отправлен, письмо почтовый сервис вернул отказом
    await page.evaluate(
      `(() => {
        const key = ${JSON.stringify(STATE_KEY)};
        const state = JSON.parse(window.localStorage.getItem(key) ?? "{}");
        const order = state.orders[state.orders.length - 1];
        const base = order.lines[0];
        order.lines = Array.from({ length: 13 }, (_, i) => ({
          ...base,
          id: 9000 + i,
          name: "Контактор вакуумный тягового привода с длинным названием, исполнение " + (i + 1),
          article: "GD-" + String(1000 + i),
          unitPrice: "8900000.00",
          quantity: 10 + i,
        }));
        order.expectedDate = "2099-01-10";
        order.status = "sent";
        order.sentAt = new Date().toISOString();
        order.sentTo = "logistics@partner.example";
        order.mail = { state: "failed", reason: "smtp_not_configured" };
        window.localStorage.setItem(key, JSON.stringify(state));
      })()`,
    );
    await page.reload();
    await expect(page.getByRole("heading", { level: 1, name: /^Заказ партнёру / })).toBeVisible();
    await expect(main.getByText("Не отправлен").first()).toBeVisible();
    await expect(main.getByText("Письмо партнёру не ушло: почта не настроена.")).toBeVisible();
    await expect(main.getByRole("link", { name: "Открыть настройки почты" })).toBeVisible();
    await expect(main.getByText("Отправьте повторно")).toBeHidden();
    await expect(page.getByText("Отправлен поставщику")).toBeHidden();
    // «Отправлен 21:45 · адрес» при несостоявшейся отправке — ложь: строка называется «Оформлен»
    // (на телефоне «Факты» — отдельная вкладка, строку проверяет vitest)
    if (width === 1512) {
      await expect(page.getByText("Оформлен", { exact: true })).toBeVisible();
      await expect(page.getByText("Отправлен", { exact: true })).toBeHidden();
    }
    await expect(page.getByRole("button", { name: "Отправить повторно" })).toBeVisible();
    await settledScreenshot(page, `snab1-order-not-sent-${String(width)}`);
    await expectNoViolations(page, `заказ, письмо не ушло, ${String(width)}`);

    // сбой отправки (почта настроена, сервер недоступен): совет «Отправьте повторно», без ссылки на настройки
    await page.evaluate(
      `(() => {
        const key = ${JSON.stringify(STATE_KEY)};
        const state = JSON.parse(window.localStorage.getItem(key) ?? "{}");
        state.orders[state.orders.length - 1].mail = { state: "failed", reason: "unavailable" };
        window.localStorage.setItem(key, JSON.stringify(state));
      })()`,
    );
    await page.reload();
    await expect(main.getByText("Письмо партнёру не ушло. Отправьте повторно.")).toBeVisible();
    await expect(main.getByRole("link", { name: "Открыть настройки почты" })).toBeHidden();
    await settledScreenshot(page, `snab1-order-send-failed-${String(width)}`);
  });
}
