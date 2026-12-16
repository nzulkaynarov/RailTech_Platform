import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// OUTBOX-INVITE-2 на MSW: шаг «Проверка и отправка» формы заявки и есть окно приглашения — «Кому · Как · Что уйдёт» те же,
// что в окне отправки; кнопка называет отправку. Выключено — прежняя форма; без почты и мессенджера переключатель недоступен.
// Снимки 1440 и 390 с axe — docs/screens/invite-request.
const HEIGHT = (width: number) => (width === 390 ? 844 : 982);

for (const width of [1440, 390] as const) {
  test.describe(`OUTBOX-INVITE-2 ${String(width)}`, () => {
    test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

    test("включено: строки отправки на шаге «Проверка», кнопка называет отправку; выключено — прежняя кнопка", async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: HEIGHT(width) });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
      const form = page.getByRole("form", { name: "Создать заявку" });
      await form.getByRole("button", { name: /^Проверка и отправка/, expanded: false }).click();
      const invite = form.getByRole("switch", { name: "Пригласить в кабинет" });
      await expect(invite).toBeChecked();
      await expect(form.getByText("Кому")).toBeVisible();
      await expect(form.getByText("Как")).toBeVisible();
      await expect(form.getByText("Что уйдёт")).toBeVisible();
      await expect(
        form.getByRole("button", { name: "Создать заявку и отправить приглашение" }),
      ).toBeVisible();
      await settledScreenshot(page, "review-on");
      await expectNoViolations(page, `проверка, приглашение включено ${String(width)}`);

      await invite.click();
      await expect(form.getByText("Что уйдёт")).toHaveCount(0);
      await expect(form.getByRole("button", { name: /^Создать заявку$/ })).toBeVisible();
      await settledScreenshot(page, "review-off");
      await expectNoViolations(page, `проверка, приглашение выключено ${String(width)}`);
    });

    test("нет ни почты, ни мессенджера: переключатель недоступен, причина названа", async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: HEIGHT(width) });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/leads?lead=L-2077&create=1&panel=open&tab=card");
      const form = page.getByRole("form", { name: "Создать заявку" });
      await form.getByRole("button", { name: /^Проверка и отправка/, expanded: false }).click();
      const invite = form.getByRole("switch", { name: "Пригласить в кабинет" });
      await expect(invite).toBeDisabled();
      await expect(
        form.getByText("Приглашения не будет: у контакта нет почты и мессенджера."),
      ).toBeVisible();
      await settledScreenshot(page, "review-no-address");
      await expectNoViolations(page, `проверка, адреса нет ${String(width)}`);
    });
  });
}
