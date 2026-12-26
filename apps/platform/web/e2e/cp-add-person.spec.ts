import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CP-ADD-PERSON на MSW: в карточке контрагента («Заявки и проекты») — «Добавить человека» (форма контакта с ФИО), совпадение по телефону
// даёт «Похоже на …», из «Переписки» человек добавляется в контакты без ввода. Снимки 1440 и 390 с axe.
const dir = process.env["E2E_SCREENSHOT_DIR"];

for (const width of [1440, 390] as const) {
  test(
    `«Добавить человека» и «Добавить в контакты» в карточке клиента, ${String(width)}`,
    { tag: "@mobile" },
    async ({ page }) => {
      test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/clients/3?panel=open&tab=card");
      const panel =
        width === 390 ? page.getByRole("dialog").last() : page.locator("#pf-context-panel");
      const contacts = panel.getByRole("region", { name: "Контакты" });
      await expect(contacts).toBeVisible();
      // на телефоне лист прокручивается внутри: кнопки блока должны быть в кадре
      await contacts.getByRole("button", { name: "Добавить человека" }).scrollIntoViewIfNeeded();
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/card-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "карточка клиента с «Добавить человека»");

      await contacts.getByRole("button", { name: "Добавить человека" }).click();
      const form = contacts.getByRole("form", { name: "Новый человек" });
      await form.getByLabel("ФИО").fill("Директор Демов");
      await form.getByLabel("Должность").fill("Директор");
      await form.getByLabel("Телефон").fill("+998 90 123 00 99");
      await form.getByRole("button", { name: "Добавить" }).click();
      await expect(form.getByText("Похоже на Малика Тестова")).toBeVisible();
      await waitForMotionEnd(page);
      // лист на телефоне прокручивается внутри: снимок самого блока формы, кнопки в кадре
      if (dir) {
        const path = `${dir}/similar-${String(width)}.png`;
        if (width === 390) await form.screenshot({ path });
        else await page.screenshot({ path, fullPage: true });
      }
      await expectNoViolations(page, "«Похоже на» в форме добавления человека");

      await form.getByRole("button", { name: "Другой человек" }).click();
      await expect(contacts.getByText("Директор Демов")).toBeVisible();
      await expect(form).toHaveCount(0);

      const conversation = panel.getByRole("region", { name: "Переписка" });
      await conversation
        .getByRole("button", { name: "Добавить в контакты: Сардор Директоров" })
        .click();
      await expect(contacts.getByText("Сардор Директоров")).toBeVisible();
      await expect(conversation.getByRole("button", { name: /Добавить в контакты/ })).toHaveCount(
        0,
      );
      expect(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")).toBe(
        true,
      );
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/added-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "человек добавлен в контакты из «Переписки»");
    },
  );
}

for (const width of [1440, 390] as const) {
  test(
    `ссылка «Добавить человека контрагента» ведёт к самой форме, ${String(width)}`,
    { tag: "@mobile" },
    async ({ page }) => {
      test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      // тот же адрес, что строит `AddPersonLink` (клиент CRM 3 — контрагент 1003 мока)
      await spaGoto(page, "/crm/clients?partner=1003&part=client&panel=open&tab=card&add=person");
      const form = page.getByRole("form", { name: "Новый человек" });
      await expect(form.getByLabel("ФИО")).toBeInViewport();
      await expect(form.getByRole("button", { name: "Добавить" })).toBeInViewport();
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/link-add-${String(width)}.png` });
      await expectNoViolations(page, "форма добавления после ссылки из окна отправки");
    },
  );
}
