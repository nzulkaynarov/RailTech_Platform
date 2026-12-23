import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// WIZARD-390: «Создать заявку» из лида на телефоне показывает мастер, а не пустое окно «Объект не выбран».
// Снимки — docs/screens/wiz390 (1512 и 390), axe 0 нарушений.
const HEIGHT = (width: number) => (width === 390 ? 844 : 982);

for (const width of [1512, 390] as const) {
  test(`мастер заявки из карточки лида доходит до «Проверки и отправки» (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: HEIGHT(width) });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?lead=L-2077&panel=open&tab=card");
    const bar = page.getByTestId("lead-actions");
    // лида ещё можно взять: на телефоне главная кнопка — «Взять», «Создать заявку» лежит в «Ещё» (UI-LAYOUT-4)
    if (width === 390) {
      await bar.getByRole("button", { name: /^Ещё: / }).click();
      await page.getByRole("menuitem", { name: "Создать заявку" }).click();
    } else {
      await bar.getByRole("link", { name: "Создать заявку" }).click();
    }
    const form = page.getByRole("form", { name: "Создать заявку" });
    await expect(form).toBeVisible();
    // пустой заглушки окна нет ни на одной ширине
    await expect(page.getByText("Объект не выбран")).toHaveCount(0);
    await expect(form.getByRole("button", { name: /^Запрос/ })).toBeVisible();
    await settledScreenshot(page, "wiz390-wizard");
    await form.getByRole("button", { name: /^Проверка и отправка/, expanded: false }).click();
    await expect(form.getByRole("button", { name: /^Проверка и отправка/ })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    await expect(page.getByText("Объект не выбран")).toHaveCount(0);
    await expectNoViolations(page, "wiz390");
    await settledScreenshot(page, "wiz390-review");
  });

  test(`мастер заявки по ссылке с письмом и из адреса открывается без заглушки (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: HEIGHT(width) });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?lead=L-2077&create=1&panel=open&tab=card&letter=1-0");
    await expect(page.getByRole("form", { name: "Создать заявку" })).toBeVisible();
    await expect(page.getByText("Объект не выбран")).toHaveCount(0);
  });
}
