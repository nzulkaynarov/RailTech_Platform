import { expect, test } from "@playwright/test";

import {
  loginAndWait,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
  confirmSend,
} from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption } from "./support/fields";

// БЕЗ-КАНАЛА-1: клиент без почты и Telegram — «Клиент принял» без файла, отчёт отправки без красных строк, мастер заявки
// не обещает письмо. Снимки — docs/screens/nochan1 (1512×982 и 390), axe 0 нарушений.
const HEIGHT = (width: number) => (width === 390 ? 844 : 982);

for (const width of [1512, 390] as const) {
  test(`КП: клиент сказал «да» по телефону — запись без файла (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: HEIGHT(width) });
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
    await page.setViewportSize({ width, height: HEIGHT(width) });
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

  test(`заявка: у контакта нет e-mail и Telegram — на проверке не обещано письмо (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: HEIGHT(width) });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?lead=L-2041&create=1&panel=open&tab=card");
    const form = page.getByRole("form", { name: "Создать заявку" });
    await form.getByRole("button", { name: /^Контакт/, expanded: false }).click();
    await form.getByRole("checkbox", { name: "Telegram лида (@aziz_demo)" }).uncheck();
    await form.getByLabel("Почта").fill("");
    await form.getByRole("button", { name: /^Проверка и отправка/, expanded: false }).click();
    await expect(
      form.getByText("Клиенту ничего не уйдёт: у контакта нет почты и мессенджера."),
    ).toBeVisible();
    await expectNoViolations(page, "nochan1 wizard");
    await settledScreenshot(page, "nochan1-wizard-review-no-channels");
  });

  test(`договор: у клиента нет адреса — «отправлено» не врёт, указан следующий шаг (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: HEIGHT(width) });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
    await page.evaluate("window.__rtMockContractUnreachable?.(111)");
    const panel = page.getByRole("region", { name: "Документы проекта" });
    await panel.getByRole("button", { name: "На согласование клиенту" }).click();
    await confirmSend(page);
    await expect(page.getByText(/Договор не отправлен: у клиента нет e-mail/)).toBeVisible();
    await expect(panel.getByText(/Клиенту не отправлено: нет e-mail/)).toBeVisible();
    await expect(page.getByText("Договор на согласовании у клиента.")).toHaveCount(0);
    await expect(panel.getByText(/Ждём ответ/)).toHaveCount(0);
    await expectNoViolations(page, "nochan1 contract");
    await settledScreenshot(page, "nochan1-contract-not-reached");
  });

  test(`колокольчик: «КП принято: отмечено сотрудником» (${String(width)})`, async ({ page }) => {
    await page.setViewportSize({ width, height: HEIGHT(width) });
    await loginAndWait(page, "director@demo.example");
    await expect
      .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
      .toBeGreaterThan(0);
    await page.evaluate(
      `window.__rtMockPushNotification?.(${JSON.stringify({
        tab: "decisions",
        needs_action: false,
        title: "КП принято: отмечено сотрудником",
        object: { kind: "quote", number: "КП-2026/113", path: "/eds/drafts/КП-2026%2F113" },
      })})`,
    );
    await page.getByRole("button", { name: /^Центр уведомлений/ }).click();
    const center = page.getByRole("dialog", { name: "Центр уведомлений" });
    await expect(center.getByText("КП принято: отмечено сотрудником")).toBeVisible();
    await waitForMotionEnd(page);
    await expectNoViolations(page, "nochan1 bell");
    await settledScreenshot(page, "nochan1-bell-accepted-by-staff");
  });
}
