import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption } from "./support/fields";
import { openLeadClose } from "./support/leadActions";

// Закрытый лид на MSW: после «Отказа» диалог и карточка одной строкой «Закрыт · Отказ», без «Взять», «Закрыть», поля
// ответа и «Диалог ведёт бот»; в закрытом списке у строки только «Открыть заново». Обе ширины, axe на каждом экране.
const WIDTHS = [1440, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

test.describe("лид закрыт: диалог, карточка, список", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`отказ → закрытый диалог, карточка и строка списка — ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=lead");
      await expect(page.getByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();

      // открытый лид: «Закрыть» есть (на телефоне — в «Ещё»), «Открыть заново» и строки итога нет
      const closer = width < 768 ? /^Ещё: / : /^Закрыть: /;
      await expect(page.getByRole("button", { name: closer })).toBeVisible();
      await expect(page.getByRole("button", { name: "Открыть заново" })).toHaveCount(0);
      await expect(page.getByTestId("lead-closed")).toHaveCount(0);

      await openLeadClose(page);
      await page.getByRole("menuitem", { name: "Отказ" }).click();
      const dialog = page.getByRole("dialog", { name: "Отказ" });
      // причины — общий справочник ERP, значения «для лида»: список открыт, виден на снимке, проверен axe
      const combobox = dialog.getByRole("combobox");
      await combobox.focus();
      await combobox.press("ArrowDown");
      const reasons = page.locator(".ant-select-dropdown .ant-select-item-option");
      await expect(reasons.first()).toBeVisible();
      await expect(page.locator('.ant-select-item-option[title="Не вышли на связь"]')).toHaveCount(
        1,
      );
      await shot(page, "close-dialog-reasons");
      await chooseOption(combobox, "Дорого");
      // список antd в открытом виде axe не проходит (его собственный `aria-allowed-attr`): проверка — с выбранной причиной
      await expectNoViolations(page, `окно «Отказ» с выбранной причиной ${String(width)}`);
      await dialog.getByRole("button", { name: "Закрыть лид" }).click();
      await expect(dialog).toBeHidden();

      // карточка: одна строка итога, единственное действие — «Открыть заново»
      await expect(page.getByTestId("lead-closed")).toHaveText("Закрыт · Отказ · Дорого");
      await expect(page.getByRole("button", { name: "Открыть заново" })).toBeVisible();
      await expect(page.getByRole("link", { name: "Ответить", exact: true })).toHaveCount(0);
      await expect(page.getByRole("button", { name: closer })).toHaveCount(0);
      await shot(page, "closed-card");
      await expectNoViolations(page, `закрытая карточка ${String(width)}`);

      // «Переписка» той же карточки: итог вместо бота, ни «Взять», ни поля ответа
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=dialog");
      const card = page.locator(".pf-lead-card");
      await expect(card.getByTestId("lead-closed")).toHaveText("Закрыт · Отказ · Дорого");
      await expect(card.getByText("Диалог ведёт бот")).toHaveCount(0);
      await expect(card.getByRole("button", { name: "Взять" })).toHaveCount(0);
      await expect(card.getByRole("textbox")).toHaveCount(0);
      await expect(card.getByRole("button", { name: "Открыть заново" })).toBeVisible();
      await shot(page, "closed-dialog");
      await expectNoViolations(page, `закрытый диалог ${String(width)}`);

      // закрытый список: у строки нет «Ответить», есть «Открыть заново»
      await spaGoto(page, "/crm/leads?view=closed");
      await expect(page.getByRole("link", { name: "Открыть карточку Отабек Демо" })).toBeVisible();
      await expect(page.getByRole("link", { name: /^Ответить Отабек Демо/ })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Открыть заново" }).first()).toBeVisible();
      // причина отказа видна и в строке списка
      await expect(page.getByTestId("lead-lost-reason").first()).toHaveText("Дорого");
      // прежняя запись без кода (L-2020): причина остаётся текстом как есть, рядом — новая запись с подписью по коду
      await expect(page.getByText("Выбрал другого поставщика").first()).toBeVisible();
      await shot(page, "closed-list");
      await expectNoViolations(page, `закрытые лиды ${String(width)}`);
    });
  }

  for (const width of WIDTHS) {
    test(`спам → в «Закрытых» статус «Спам», подтверждение не обещает «уйдёт из списков» — ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=lead");
      await expect(page.getByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();

      await openLeadClose(page);
      await page.getByRole("menuitem", { name: "Спам" }).click();
      const dialog = page.getByRole("dialog", { name: "Спам" });
      await expect(dialog).toContainText("Лид закроется как спам. Найти его можно в «Закрытых»");
      await expect(dialog).not.toContainText("уйдёт из списков");
      await shot(page, "spam-confirm");
      await expectNoViolations(page, `подтверждение спама ${String(width)}`);
      await dialog.getByRole("button", { name: "В спам" }).click();
      await expect(dialog).toBeHidden();
      await expect(page.getByTestId("lead-closed")).toHaveText("Закрыт · Спам");

      // та же строка в «Закрытых»: статус «Спам», не «Отказ»
      await spaGoto(page, "/crm/leads?view=closed");
      const row = page.getByRole("row").filter({ hasText: "Отабек Демо" });
      const card = page.getByRole("listitem").filter({ hasText: "Отабек Демо" });
      const where = width < 768 ? card : row;
      await expect(where.getByText("Спам", { exact: true })).toBeVisible();
      await expect(where.getByText("Отказ", { exact: true })).toHaveCount(0);
      await shot(page, "spam-list");
      await expectNoViolations(page, `спам в закрытых ${String(width)}`);
    });
  }
});
