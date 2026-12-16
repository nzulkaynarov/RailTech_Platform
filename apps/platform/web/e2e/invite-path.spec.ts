import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import {
  loginAndWait,
  partnerCard,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
} from "./support/app";

// INVITE-PATH на MSW: блок «Приглашение в кабинет» стоит под контактами клиента, до первой отправки кнопка «Пригласить»,
// после — «Отправить ещё раз»; форма приглашения сотрудника с полем зоны ответственности. 1440 и 390, axe (WCAG 2.1 AA).

async function expectNoViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

test(
  "карточка клиента: «Пригласить» под контактами, после отправки — «Отправить ещё раз»",
  { tag: "@mobile" },
  async ({ page, isMobile }) => {
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/clients/7?panel=open&tab=card");
    const card = isMobile
      ? page.getByRole("dialog", { name: "Карточка контрагента" })
      : page.locator("#pf-context-panel");
    const invitation = card.getByRole("region", { name: "Приглашение в кабинет" });
    await invitation.scrollIntoViewIfNeeded();
    await expect(invitation.getByText("не отправлялось")).toBeVisible();
    await expect(invitation.getByRole("button", { name: "Отправить ещё раз" })).toHaveCount(0);
    await settledScreenshot(page, "client-invite-first");
    await expectNoViolations(page, "приглашения не было");

    await invitation.getByRole("button", { name: "Пригласить" }).click();
    const confirm = page.getByRole("dialog", { name: "Отправить приглашение в Кабинет?" });
    await confirm.getByRole("button", { name: "Отправить", exact: true }).click();
    await expect(confirm).toBeHidden();
    await expect(invitation.getByRole("button", { name: "Отправить ещё раз" })).toBeVisible();
    await settledScreenshot(page, "client-invite-sent");
    await expectNoViolations(page, "приглашение отправлено");
  },
);

test(
  "приглашение сотрудника: поле «Зона ответственности»",
  { tag: "@mobile" },
  async ({ page }) => {
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/org?invite=open&panel=open");
    const zone = page.getByLabel("Зона ответственности (необязательно)");
    // Поле стоит ниже списка ролей: прокрутить к нему и раскрыть список, чтобы на снимке были «зона · нынешний ответственный»
    await zone.scrollIntoViewIfNeeded();
    await expect(zone).toBeVisible();
    await settledScreenshot(page, "employee-invite-zone");
    await zone.click();
    await expect(page.locator(".ant-select-item-option").first()).toBeVisible();
    await settledScreenshot(page, "employee-invite-zone-open");
    await page.keyboard.press("Escape");
    await expectNoViolations(page, "форма приглашения");
  },
);

test(
  "карточка партнёра: менеджер с записью по клиентам приглашает контакт, прав доступа не меняет",
  { tag: "@mobile" },
  async ({ page }) => {
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/erp/catalog?part=suppliers&supplier=1");
    const card = partnerCard(page, "ООО «Поставщик Север»");
    const block = card.getByRole("region", { name: "Доступ в кабинет" });
    await block.scrollIntoViewIfNeeded();
    await expect(block.getByRole("button", { name: /Пригласить/ })).toBeVisible();
    await expect(block.getByRole("button", { name: "Добавить контакт" })).toHaveCount(0);
    await settledScreenshot(page, "partner-invite-by-manager");
    await expectNoViolations(page, "приглашение контакта партнёра менеджером");
  },
);
