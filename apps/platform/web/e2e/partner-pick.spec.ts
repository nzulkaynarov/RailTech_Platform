import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { openLeadClose } from "./support/leadActions";

// PARTNER-PICK на MSW: окно «Передан партнёру» ищет среди тех же компаний, что «Контрагенты → Партнёры» (в том числе
// поставщик без отношения «партнёр с кабинетом»), поиск по названию — на сервере; клиент без этой роли в списке не
// появляется. Обе ширины, axe на открытом, пустом и выбранном списке.
const WIDTHS = [1512, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

test.describe("PARTNER-PICK: партнёр в окне «Передан партнёру»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`открыть, найти, выбрать, закрыть лид — ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=card");
      await expect(page.getByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();

      await openLeadClose(page);
      await page.getByRole("menuitem", { name: "Передан партнёру" }).click();
      const dialog = page.getByRole("dialog", { name: "Передан партнёру" });
      await expect(dialog).toBeVisible();

      // открытый список: партнёры «Контрагентов», клиентов нет
      const field = dialog.getByRole("combobox");
      await field.click();
      await expect(page.getByTitle("ООО «Поставщик Запад»")).toBeVisible();
      await expect(page.getByTitle("АО «Южный Металл»")).toBeVisible();
      await expect(page.getByTitle("АО «Демо-Путь»")).toHaveCount(0);
      // организация-адресат («Роль не указана») и кандидат с заявкой — не партнёры вкладки
      await expect(page.getByTitle("ГНИ Мирабадского района")).toHaveCount(0);
      await expect(page.getByTitle("ООО «Кандидат Север»")).toHaveCount(0);
      await shot(page, "list-open");
      await expectNoViolations(page, `открытый список партнёров ${String(width)}`);

      // пустой список
      await field.fill("Нет такого");
      await expect(page.getByText("Ничего не найдено")).toBeVisible();
      await shot(page, "list-empty");
      await expectNoViolations(page, `пустой список партнёров ${String(width)}`);

      // клиент по названию не находится, поставщик без отношения «партнёр с кабинетом» — находится
      await field.fill("Демо-Путь");
      await expect(page.getByText("Ничего не найдено")).toBeVisible();
      await field.fill("Запад");
      await page.getByTitle("ООО «Поставщик Запад»").click();
      await shot(page, "picked");
      await expectNoViolations(page, `выбранный партнёр ${String(width)}`);
      await dialog.getByRole("button", { name: "Закрыть лид" }).click();
      await expect(dialog).toBeHidden();
      await expect(page.getByRole("link", { name: "ООО «Поставщик Запад»" })).toBeVisible();
    });
  }
});
