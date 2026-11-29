import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption } from "./support/fields";

// БЕЗ-КАНАЛА-1: клиент без почты и Telegram — «Клиент принял» без файла, отчёт отправки без красных строк, мастер заявки
// не обещает письмо. Снимки — docs/screens/nochan1 (1440 и 390), axe 0 нарушений.
for (const width of [1440, 390] as const) {
  test(`КП: клиент сказал «да» по телефону — запись без файла (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/113")}`);
    const card = page.locator(".ant-card", {
      has: page.getByRole("heading", { name: "Решение клиента" }),
    });
    await card.getByRole("button", { name: "Клиент принял" }).click();
    const dialog = page.getByRole("dialog", { name: "Клиент принял КП" });
    await chooseOption(dialog.getByLabel("Как клиент сообщил"), "телефон");
    await dialog.getByLabel("Кто со стороны клиента").fill("Каримов А., снабженец");
    await dialog.getByLabel("Что ответил клиент").fill("Согласен с КП");
    await expect(dialog.getByText("Письмо или скан, если есть")).toBeVisible();
    await expectNoViolations(page, "nochan1");
    await settledScreenshot(page, "nochan1-kp-accept-no-file");
    await dialog.getByRole("button", { name: "Записать" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(card.getByText(/^Клиент принял КП\./)).toBeVisible();
    await expect(card.getByText("Отмечено сотрудником")).toBeVisible();
    await expect(card.getByRole("link", { name: /Подтверждение:/ })).toHaveCount(0);
    await expectNoViolations(page, "nochan1");
    await settledScreenshot(page, "nochan1-kp-accepted-no-file");
  });

  test(`КП: клиент без каналов — одна заметка вместо красных строк (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/119")}`);
    const heading = page.getByRole("heading", { name: "Отправка клиенту" });
    await expect(heading).toBeVisible();
    await expect(page.getByText(/Каналов нет:/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Передано клиенту" })).toBeVisible();
    await expect(page.getByRole("list", { name: "Каналы отправки" })).toHaveCount(0);
    await expectNoViolations(page, "nochan1");
    await settledScreenshot(page, "nochan1-kp-send-no-channels");
  });
}

test("заявка: у контакта нет e-mail и Telegram — на проверке не обещано письмо (1440)", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await loginAndWait(page, "manager@demo.example");
  await spaGoto(page, "/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
  const form = page.getByRole("form", { name: "Создать заявку" });
  await form.getByRole("button", { name: /^Контакт/, expanded: false }).click();
  await form.getByRole("checkbox", { name: "Telegram лида (@aziz_demo)" }).uncheck();
  await form.getByLabel("Почта").fill("");
  await form.getByRole("button", { name: /^Проверка и отправка/, expanded: false }).click();
  await expect(
    form.getByText("Клиент ничего не получит: у контакта нет почты и мессенджера."),
  ).toBeVisible();
  await expectNoViolations(page, "nochan1 wizard");
  await settledScreenshot(page, "nochan1-wizard-review-no-channels");
});
