import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, partnerCard, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// INVITE-CONFIRM на MSW: «Отправить ещё раз» в карточке клиента открывает окно «Кому · Как · Что уйдёт»; письмо уходит
// после «Отправить»; «Отозвать приглашение» гасит ссылку, статус — «Приглашение отозвано». Снимки 1440 и 390 с axe.
const dir = process.env["E2E_SCREENSHOT_DIR"];

for (const width of [1440, 390] as const) {
  test(
    `приглашение в Кабинет: окно отправки и отзыв, ${String(width)}`,
    { tag: "@mobile" },
    async ({ page }) => {
      test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/clients/6?panel=open&tab=card");
      const panel =
        width === 390 ? page.getByRole("dialog").last() : page.locator("#pf-context-panel");
      const invitation = panel.getByRole("region", { name: "Приглашение в кабинет" });
      await expect(invitation).toBeVisible();
      await invitation.getByRole("button", { name: "Отправить ещё раз" }).click();
      const dialog = page.getByRole("dialog", { name: "Отправить приглашение в Кабинет?" });
      await expect(dialog.getByText("Дилноза Терминалова")).toBeVisible();
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/send-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "окно отправки приглашения");
      await dialog.getByRole("button", { name: "Отправить" }).click();
      await expect(dialog).toHaveCount(0);

      await invitation.getByRole("button", { name: "Отозвать приглашение" }).click();
      const revoke = page.getByRole("dialog", { name: "Отозвать приглашение?" });
      await waitForMotionEnd(page);
      if (dir)
        await page.screenshot({ path: `${dir}/revoke-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "окно отзыва приглашения");
      await revoke.getByRole("button", { name: "Отозвать" }).click();
      await expect(invitation.getByText(/Приглашение отозвано/)).toBeVisible();
      await expect(invitation.getByRole("button", { name: "Отозвать приглашение" })).toHaveCount(0);
      await waitForMotionEnd(page);
      if (dir)
        await page.screenshot({ path: `${dir}/revoked-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "приглашение отозвано");
    },
  );
}

/** Кандидату «Восток Снаб» (письмо ему не ушло) стираем почту в ответе списка: тогда в строке есть «Пригласить в Кабинет». */
async function candidateWithoutEmail(page: Page): Promise<void> {
  await page.addInitScript(`(() => {
    const original = window.fetch.bind(window);
    window.fetch = async (...args) => {
      const response = await original(...args);
      const first = args[0];
      const url = typeof first === "string" ? first : first instanceof Request ? first.url : String(first);
      if (!/\\/erp\\/catalog\\/partner-applications(\\?|$)/.test(url)) return response;
      const body = await response.clone().json();
      for (const item of body.items ?? []) {
        if (item.id === "102") { item.email = ""; item.invite_delivery = null; }
      }
      return new Response(JSON.stringify(body), { status: response.status, headers: response.headers });
    };
  })()`);
}

for (const width of [1440, 390] as const) {
  test(
    `приглашение в Кабинет: окно на карточке партнёра, право выбирается в нём же, ${String(width)}`,
    { tag: "@mobile" },
    async ({ page }) => {
      test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/erp/catalog?part=suppliers&supplier=1");
      const card = partnerCard(page, "ООО «Поставщик Север»");
      const block = card.getByRole("region", { name: "Доступ в кабинет" });
      await expect(block.getByText("Не открыт")).toBeVisible();
      const hidePanel = page.locator("#pf-context-panel .pf-panel-hide");
      if (width === 390 && (await hidePanel.isVisible())) await hidePanel.click();
      await block.getByRole("button", { name: "Пригласить: Азиз Тошматов" }).click();
      const dialog = page.getByRole("dialog", { name: "Отправить приглашение в Кабинет?" });
      await expect(dialog.getByText("Азиз Тошматов")).toBeVisible();
      await expect(dialog.getByRole("switch", { name: "Может подтверждать" })).toBeChecked();
      await expect(page.getByRole("dialog", { name: "Пригласить в кабинет" })).toHaveCount(0);
      await waitForMotionEnd(page);
      if (dir)
        await page.screenshot({
          path: `${dir}/supplier-send-${String(width)}.png`,
          fullPage: true,
        });
      await expectNoViolations(page, "окно отправки приглашения · карточка партнёра");
      await dialog.getByRole("button", { name: "Отмена" }).click();
      await expect(dialog).toHaveCount(0);
    },
  );

  test(
    `приглашение в Кабинет: окно у кандидата в партнёры, ${String(width)}`,
    { tag: "@mobile" },
    async ({ page }) => {
      test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await candidateWithoutEmail(page);
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/crm/clients?view=waiting");
      await page
        .getByRole("radiogroup", { name: "Фильтр заявок" })
        .getByText("Все заявки", { exact: true })
        .click();
      const list = page.getByRole(width === 390 ? "list" : "table", {
        name: "Очередь заявок кандидатов в партнёры",
      });
      await list
        .getByRole("row", { name: /Восток Снаб/ })
        .or(list.getByRole("listitem").filter({ hasText: "Восток Снаб" }))
        .getByRole("button", { name: "Пригласить в Кабинет" })
        .click();
      const form = page.getByRole("dialog", { name: /Приглашение в Кабинет: ООО «Восток Снаб»/ });
      await form.getByLabel("Почта кандидата").fill("kandidat@demo.example");
      await form.getByRole("button", { name: "Далее" }).click();
      const dialog = page.getByRole("dialog", { name: "Отправить приглашение в Кабинет?" });
      await expect(dialog.getByText("kandidat@demo.example")).toBeVisible();
      await waitForMotionEnd(page);
      if (dir)
        await page.screenshot({
          path: `${dir}/candidate-send-${String(width)}.png`,
          fullPage: true,
        });
      await expectNoViolations(page, "окно отправки приглашения · кандидат в партнёры");
      await dialog.getByRole("button", { name: "Отмена" }).click();
      await expect(dialog).toHaveCount(0);
    },
  );
}
