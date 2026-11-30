import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { pickFiles } from "./support/fields";

// WIZ-CONTACT-2: у лида, уже привязанного к клиенту, мастер выбирает контакт, которого CRM узнала самого лида, а не основной
// контакт компании; если лида компания не знает — он новый контакт. Снимки — docs/screens/wizcontact2 (1512 и 390), axe 0.
const LETTER = {
  name: "pismo.pdf",
  mimeType: "application/pdf",
  buffer: Buffer.from("%PDF-1.4\n% демо-письмо\n"),
};
const HEIGHT = (width: number) => (width === 390 ? 844 : 982);

for (const width of [1512, 390] as const) {
  test(`мастер заявки: лид с клиентом — контакт лида, не основной контакт компании (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: HEIGHT(width) });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?lead=L-2100&create=1&panel=open&tab=card");
    const form = page.getByRole("form", { name: "Создать заявку" });
    // у лида с клиентом форма открывается сразу на «Контакте»
    const collapsed = form.getByRole("button", { name: /^Контакт/, expanded: false });
    if (await collapsed.count()) await collapsed.click();
    const pick = form.getByLabel("Контакт клиента");
    await expect(pick).toBeAttached();
    await expect(form.getByText("Малика Тестова").first()).toBeVisible();
    await expect(form.getByText("Бобур Снабженцев")).toHaveCount(0);
    await expectNoViolations(page, "wizcontact2-contact");
    await settledScreenshot(page, "wizcontact2-contact-linked");

    await form.getByRole("button", { name: /^Запрос/, expanded: false }).click();
    await pickFiles(form.getByLabel("Письмо или файл запроса"), LETTER);
    await expect(form.getByText(`Загружено: ${LETTER.name}`)).toBeVisible();
    await form.getByRole("button", { name: /^Проверка и отправка/, expanded: false }).click();
    await expect(form.getByRole("button", { name: /^Контакт/ })).toContainText("Малика Тестова");
    await expect(form.getByRole("button", { name: /^Контакт/ })).not.toContainText("Бобур");
    await expectNoViolations(page, "wizcontact2-review");
    await settledScreenshot(page, "wizcontact2-review-linked");
    await form.getByRole("button", { name: /Создать заявку/ }).click();
    await expect(page.getByRole("status").filter({ hasText: "Заявка создана" })).toBeVisible();
  });

  test(`мастер заявки: лида компания не знает — он новый контакт (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: HEIGHT(width) });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?lead=L-2101&create=1&panel=open&tab=card");
    const form = page.getByRole("form", { name: "Создать заявку" });
    // у лида с клиентом форма открывается сразу на «Контакте»
    const collapsed = form.getByRole("button", { name: /^Контакт/, expanded: false });
    if (await collapsed.count()) await collapsed.click();
    await expect(form.getByLabel("Имя")).toHaveValue("Новый Человек");
    await expect(form.getByLabel("Телефон")).toHaveValue("+998909990000");
    await expectNoViolations(page, "wizcontact2-new");
    await settledScreenshot(page, "wizcontact2-contact-new-person");
  });
}
