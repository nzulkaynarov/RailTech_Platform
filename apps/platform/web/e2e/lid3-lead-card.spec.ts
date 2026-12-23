import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption } from "./support/fields";
import { openLeadClose } from "./support/leadActions";

// ЛИД-3 · одна карточка лида справа (владелец 2026-11-30, доски 141–146): вкладки «Переписка» · «О лиде» · «Похожие», один
// набор действий («Взять», «Ответить», «Закрыть»…); адреса `/crm/leads/L-…`, `?chat=1`, `/crm/messages` открывают ту же
// карточку. Снимки 1512 и 390 — `E2E_SCREENSHOT_DIR` (docs/screens/LID-3).

const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

function card(page: Page, width: number) {
  return width > 600
    ? page.locator("#pf-context-panel")
    : page.getByRole("dialog", { name: "Карточка лида" });
}

for (const { width, height } of SIZES) {
  test.describe(`Карточка лида, ${String(width)}`, () => {
    test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

    test.beforeEach(async ({ page }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "manager@demo.example");
    });

    test("строка списка → «Переписка» сразу, «О лиде», действия одни и те же; снимки и axe", async ({
      page,
    }) => {
      await spaGoto(page, "/crm/leads?view=all");
      const rows = page.getByRole(width > 600 ? "table" : "list", { name: /Лиды/ });
      // один щелчок по имени — карточка на вкладке «Переписка», поле ответа на месте
      await rows.getByRole("link", { name: "Открыть карточку Отабек Демо" }).click();
      const panel = card(page, width);
      await expect(panel.getByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();
      await expect(page.getByRole("tab", { name: "Переписка", selected: true })).toBeVisible();
      await expect(page.getByLabel("Сообщение клиенту")).toBeVisible();
      await settledScreenshot(page, "lid3-dialog");
      await expectNoViolations(page, "карточка · переписка");

      await page.getByRole("tab", { name: "О лиде" }).click();
      await expect(panel.getByText("Контакты")).toBeVisible();
      await expect(
        panel.getByRole("button", { name: width > 600 ? /^Закрыть: / : /^Ещё: / }),
      ).toBeVisible();
      await settledScreenshot(page, "lid3-about");
      await expectNoViolations(page, "карточка · о лиде");
    });

    test("лид без ведущего: «Взять» в карточке, после — поле ответа", async ({ page }) => {
      await spaGoto(page, "/crm/leads?lead=L-2081&panel=open&tab=dialog");
      const panel = card(page, width);
      await expect(panel.getByRole("button", { name: "Взять", exact: true })).toBeVisible();
      await expect(panel.getByRole("button", { name: "Ответить" })).toHaveCount(0);
      await settledScreenshot(page, "lid3-take");
      await panel.getByRole("button", { name: "Взять", exact: true }).click();
      await expect(page.getByLabel("Сообщение клиенту")).toBeVisible();
      await expect(panel.getByRole("button", { name: "Взять", exact: true })).toHaveCount(0);
    });

    test("«Похожие»: у лида, закрытого как «Дубль», вкладка ведёт на оригинал; без дубля её нет", async ({
      page,
    }) => {
      // без дубля: вкладки нет, адрес `tab=similar` открывает «Переписку»
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=similar");
      const panel = card(page, width);
      await expect(panel.getByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();
      await expect(page.getByRole("tab", { name: "Похожие" })).toHaveCount(0);
      await expect(page.getByRole("tab", { name: "Переписка", selected: true })).toBeVisible();

      // закрываем как «Дубль» лида L-2041
      await openLeadClose(page, panel);
      await page.getByRole("menuitem", { name: "Дубль" }).click();
      const dialog = page.getByRole("dialog", { name: "Дубль" });
      const search = dialog.getByRole("combobox");
      await search.click();
      await search.fill("Азиз");
      await chooseOption(search, "Азиз Демо · L-2041");
      await dialog.getByRole("button", { name: "Это дубль" }).click();
      await expect(dialog).toBeHidden();

      await page.getByRole("tab", { name: "Похожие" }).click();
      await expect(page).toHaveURL(/tab=similar/);
      await expect(panel.getByRole("heading", { name: "Похожие" })).toBeVisible();
      const original = panel.locator(".pf-sim").getByRole("link", { name: "L-2041" });
      await expect(original).toBeVisible();
      await settledScreenshot(page, "lid3-similar");
      await expectNoViolations(page, "карточка · похожие");
      await original.click();
      await expect(page).toHaveURL(/lead=L-2041/);
      await expect(
        card(page, width).getByRole("heading", { level: 3, name: "Азиз Демо" }),
      ).toBeVisible();
    });

    test("старые адреса открывают ту же карточку", async ({ page }) => {
      for (const [from, to] of [
        ["/crm/leads/L-2041", /\/crm\/leads\?lead=L-2041&panel=open&tab=dialog$/],
        ["/crm/leads?lead=L-2041&chat=1", /\/crm\/leads\?lead=L-2041&panel=open&tab=dialog$/],
        ["/crm/messages?lead=L-2041", /\/crm\/leads\?lead=L-2041&panel=open&tab=dialog$/],
        [
          "/crm/leads?lead=L-2041&panel=open&tab=card",
          /\/crm\/leads\?lead=L-2041&panel=open&tab=lead$/,
        ],
      ] as const) {
        await page.goto(from);
        await expect(page, from).toHaveURL(to);
        await expect(
          card(page, width).getByRole("heading", { level: 3, name: "Азиз Демо" }),
        ).toBeVisible();
      }
    });
  });
}
