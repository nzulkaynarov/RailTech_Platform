import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOrAddAddressee } from "./support/fields";

// PARTNER-GUARD: компания, у которой уже заявка на подключение партнёром, не должна получить «клиентское» приглашение
// в кабинет само. Лид с такой компанией — предупреждение над «Кто это?» и «Партнёр» заранее; «Клиент» остаётся, на проверке
// «Пригласить в кабинет» выключено (тело заявки — `invite: false`). Обычный клиент — включено, поля в теле нет.
// Снимки 1512 и 390 — docs/screens/pguard, axe 0 нарушений.
const WARNING = "У компании открыта заявка на подключение партнёром";
const LEAD = "/crm/leads?lead=L-2095&create=1&panel=open&tab=card";
const HEIGHT = (width: number) => (width === 390 ? 844 : 982);

for (const width of [1512, 390] as const) {
  test.describe(`PARTNER-GUARD ${String(width)}`, () => {
    test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

    test("лид кандидата: предупреждение, «Партнёр» заранее; «Клиент» — приглашение выключено", async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: HEIGHT(width) });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, LEAD);
      const who = page.getByRole("group", { name: "Кто это?" });
      await expect(who.getByText(WARNING)).toBeVisible();
      await expect(who.getByRole("radio", { name: "Партнёр" })).toBeChecked();
      await settledScreenshot(page, "who-warning");
      await expectNoViolations(page, `предупреждение ${String(width)}`);

      await who.getByRole("radio", { name: "Клиент" }).check();
      const form = page.getByRole("form", { name: "Создать заявку" });
      await form.getByRole("button", { name: /^Проверка и отправка/, expanded: false }).click();
      const invite = form.getByRole("switch", { name: "Пригласить в кабинет" });
      await expect(invite).not.toBeChecked();
      await expect(form.getByText(/Приглашения в кабинет не будет\./)).toBeVisible();
      await settledScreenshot(page, "review-invite-off");
      await expectNoViolations(page, `проверка, приглашение выключено ${String(width)}`);

      // сотрудник решает сам: включил — строка снова обещает кабинет
      await invite.click();
      await expect(invite).toBeChecked();
      await expect(form.getByText(/и кнопку «Открыть кабинет»/)).toBeVisible();
    });

    test("обычный клиент: предупреждения нет, приглашение включено", async ({ page }) => {
      await page.setViewportSize({ width, height: HEIGHT(width) });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
      await expect(page.getByRole("group", { name: "Кто это?" })).toBeVisible();
      await expect(page.getByText(WARNING)).toHaveCount(0);
      const form = page.getByRole("form", { name: "Создать заявку" });
      // у лида только Telegram: сотрудник отмечает «это его Telegram»
      await form.getByRole("button", { name: /^Контакт/, expanded: false }).click();
      await form.getByRole("checkbox", { name: /^Telegram лида/ }).check();
      await form.getByRole("button", { name: /^Проверка и отправка/, expanded: false }).click();
      await expect(form.getByRole("switch", { name: "Пригласить в кабинет" })).toBeChecked();
      await settledScreenshot(page, "review-invite-on");
      await expectNoViolations(page, `проверка, приглашение включено ${String(width)}`);
    });

    test("«Создать → Заявка» с выбранной компанией-кандидатом: предупреждение у компании", async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: HEIGHT(width) });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/clients?create=1&panel=open");
      const form = page.getByRole("form", { name: "Создать заявку" });
      await chooseOrAddAddressee(page, "Candidate Pump Demo Co", "Название компании");
      await expect(form.getByText(WARNING)).toBeVisible();
      await settledScreenshot(page, "company-warning");
      await expectNoViolations(page, `компания, предупреждение ${String(width)}`);
    });

    test("заявка клиента из письма: почта человека у открытой заявки партнёра — предупреждение, приглашение выключено", async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: HEIGHT(width) });
      await loginAndWait(page, "universal@demo.example");
      await spaGoto(page, `/eds/inbox/${encodeURIComponent("ВХ-108/26")}`);
      await page.getByRole("button", { name: "Заявка клиента" }).click();
      const sheet = page.getByRole("dialog", { name: "ВХ-108/26: заявка клиента" });
      // компанию завели по названию из письма: у неё подсказки нет, предупреждает почта человека
      await chooseOrAddAddressee(page, "ГНИ Демо-района", "Название компании");
      await expect(sheet.getByText(WARNING)).toHaveCount(0);
      await sheet.getByRole("button", { name: /^Контакт/, expanded: false }).click();
      await sheet.getByLabel("Имя").fill("Лю Вэй");
      await sheet.getByLabel("Почта").fill("partner.letter@candidate.example");
      await sheet.getByRole("button", { name: /^Клиент/, expanded: false }).click();
      await expect(sheet.getByText(WARNING)).toBeVisible();
      await settledScreenshot(page, "letter-warning");
      await expectNoViolations(page, `письмо, предупреждение ${String(width)}`);

      await sheet.getByRole("button", { name: /^Проверка и отправка/, expanded: false }).click();
      await expect(sheet.getByRole("switch", { name: "Пригласить в кабинет" })).not.toBeChecked();
      await expect(sheet.getByText(/Приглашения в кабинет не будет\./)).toBeVisible();
      await settledScreenshot(page, "letter-review-invite-off");
      await expectNoViolations(page, `письмо, проверка ${String(width)}`);
    });
  });
}
