import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// WIZ-CONTACT: выбор существующей компании в мастере заявки из лида не подменяет контакт лида и не снимает согласие.
// Снимки — docs/screens/wizcontact (1512 и 390), axe 0 нарушений.
const HEIGHT = (width: number) => (width === 390 ? 844 : 982);

for (const width of [1512, 390] as const) {
  test(`мастер заявки: после выбора компании контакт лида остаётся (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: HEIGHT(width) });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?lead=L-2077&create=1&panel=open&tab=card");
    const form = page.getByRole("form", { name: "Создать заявку" });
    await form.getByRole("button", { name: /^Контакт/, expanded: false }).click();
    await form.getByRole("checkbox", { name: "Согласие получено" }).check();
    await form.getByRole("button", { name: /^Клиент/, expanded: false }).click();
    const company = form.getByLabel("Название компании");
    await company.click();
    await company.fill("Рельс");
    await page.getByTitle("ООО Рельс-Сервис Демо").click();
    await form.getByRole("button", { name: /^Контакт/, expanded: false }).click();
    await expect(form.getByLabel("Контакт клиента")).toBeAttached();
    await expect(form.getByLabel("Имя")).toHaveValue("Звонок Демо");
    await expect(form.getByLabel("Телефон")).toHaveValue("+998900000077");
    await expect(form.getByRole("checkbox", { name: "Согласие получено" })).toBeChecked();
    await expectNoViolations(page, "wizcontact");
    await settledScreenshot(page, "wizcontact-contact-kept");
  });
}
