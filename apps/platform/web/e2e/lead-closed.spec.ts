import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption } from "./support/fields";

// Закрытый лид на MSW: после «Отказа» диалог и карточка одной строкой «Закрыт · Отказ», без «Забрать», «Закрыть», поля
// ответа и «Диалог ведёт бот»; в закрытом списке у строки только «Открыть заново». Обе ширины, axe на каждом экране.
const WIDTHS = [1512, 390] as const;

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
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=card");
      await expect(page.getByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();

      // открытый лид: «Закрыть» есть, «Открыть заново» и строки итога нет
      await expect(page.getByRole("button", { name: /^Закрыть: / })).toBeVisible();
      await expect(page.getByRole("button", { name: "Открыть заново" })).toHaveCount(0);
      await expect(page.getByTestId("lead-closed")).toHaveCount(0);

      await page.getByRole("button", { name: /^Закрыть: / }).click();
      await page.getByRole("menuitem", { name: "Отказ" }).click();
      const dialog = page.getByRole("dialog", { name: "Отказ" });
      await chooseOption(dialog.getByRole("combobox"), "Дорого");
      await dialog.getByRole("button", { name: "Закрыть лид" }).click();
      await expect(dialog).toBeHidden();

      // карточка: одна строка итога, единственное действие — «Открыть заново»
      await expect(page.getByTestId("lead-closed")).toHaveText("Закрыт · Отказ · Дорого");
      await expect(page.getByRole("button", { name: "Открыть заново" })).toBeVisible();
      await expect(page.getByRole("link", { name: "Ответить", exact: true })).toHaveCount(0);
      await expect(page.getByRole("button", { name: /^Закрыть: / })).toHaveCount(0);
      await shot(page, "closed-card");
      await expectNoViolations(page, `закрытая карточка ${String(width)}`);

      // диалог: итог вместо бота, ни «Забрать», ни поля ответа
      await spaGoto(page, "/crm/leads?lead=L-2050&chat=1");
      const head = page.locator(".pf-msg-dialog-head");
      await expect(head.getByTestId("lead-closed")).toHaveText("Закрыт · Отказ · Дорого");
      const thread = page.locator(".pf-msg-dialog");
      await expect(thread.getByText("Диалог ведёт бот")).toHaveCount(0);
      await expect(thread.getByRole("button", { name: "Забрать" })).toHaveCount(0);
      await expect(thread.getByRole("textbox")).toHaveCount(0);
      if (width < 768) {
        await head.getByRole("button", { name: "Карточка" }).click();
        await expect(page.getByRole("button", { name: "Открыть заново" })).toBeVisible();
      } else {
        await expect(head.getByRole("button", { name: "Открыть заново" })).toBeVisible();
      }
      await shot(page, "closed-dialog");
      await expectNoViolations(page, `закрытый диалог ${String(width)}`);

      // закрытый список: у строки нет «Ответить», есть «Открыть заново»
      await spaGoto(page, "/crm/leads?view=closed");
      await expect(page.getByRole("link", { name: "Открыть карточку Отабек Демо" })).toBeVisible();
      await expect(page.getByRole("link", { name: /^Ответить Отабек Демо/ })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Открыть заново" }).first()).toBeVisible();
      // причина отказа видна и в строке списка
      await expect(page.getByTestId("lead-lost-reason").first()).toHaveText("Дорого");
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
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=card");
      await expect(page.getByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();

      await page.getByRole("button", { name: /^Закрыть: / }).click();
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
