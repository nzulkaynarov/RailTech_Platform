import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { openLeadClose } from "./support/leadActions";

// LEAD-CLOSE-2 на MSW: «Закрыть» → «Передан партнёру» в карточке лида. Окно с выбором партнёра и комментарием; закрытая
// карточка называет компанию ссылкой; в «Истории» карточки партнёра — переданный лид со ссылкой назад. Обе ширины, axe на
// каждом экране.
const WIDTHS = [1512, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

test.describe("LEAD-CLOSE-2: лид передан партнёру", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`закрыть, увидеть в карточке и в истории партнёра — ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=lead");
      await expect(page.getByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();

      await openLeadClose(page);
      await page.getByRole("menuitem", { name: "Передан партнёру" }).click();
      const dialog = page.getByRole("dialog", { name: "Передан партнёру" });
      await expect(dialog).toBeVisible();
      await expect(dialog.getByText(/Клиенту и партнёру ничего не отправляется/)).toBeVisible();

      // без партнёра окно не закрывает лид
      await dialog.getByRole("button", { name: "Закрыть лид" }).click();
      await expect(dialog.getByText("Выберите партнёра из списка")).toBeVisible();

      await dialog.getByRole("combobox").fill("Южный");
      await page.getByTitle("АО «Южный Металл»").click();
      await dialog.getByRole("textbox", { name: /Комментарий/ }).fill("Их регион, звонить им");
      await shot(page, "close-dialog");
      await expectNoViolations(page, `окно «Передан партнёру» ${String(width)}`);
      await dialog.getByRole("button", { name: "Закрыть лид" }).click();
      await expect(dialog).toBeHidden();

      // закрытая карточка: исход словами, партнёр — ссылка; «Отказа» нет
      const link = page.getByRole("link", { name: "АО «Южный Металл»" });
      await expect(link).toBeVisible();
      await expect(page.getByText("Их регион, звонить им")).toBeVisible();
      await expect(page.getByText("Отказ", { exact: true })).toHaveCount(0);
      await shot(page, "closed-card");
      await expectNoViolations(page, `закрытая карточка ${String(width)}`);

      // список лидов: во вкладке «Закрытые» исход — «Передан партнёру», не «Отказ»; фильтр по статусу его не берёт
      await spaGoto(page, "/crm/leads?view=closed");
      const handedRow = page.getByText("Передан партнёру", { exact: true });
      await expect(handedRow).toHaveCount(1);
      await expect(page.getByText("Отказ", { exact: true })).toHaveCount(1); // только «Отказ Демо»
      await shot(page, "closed-list");
      await expectNoViolations(page, `закрытые лиды ${String(width)}`);
      await spaGoto(page, "/crm/leads?lead=L-2050&panel=open&tab=lead");
      const link2 = page.getByRole("link", { name: "АО «Южный Металл»" });
      await expect(link2).toBeVisible();

      // карточка партнёра: «История» — лид со ссылкой назад
      await link2.click();
      await expect(page).toHaveURL(/partner=2/);
      await page.getByRole("tab", { name: "История" }).click();
      const back = page.getByRole("link", { name: /L-2050/ });
      await expect(back).toBeVisible();
      await shot(page, "partner-history");
      await expectNoViolations(page, `история партнёра ${String(width)}`);
      await back.click();
      await expect(page).toHaveURL(/lead=L-2050/);
    });
  }
});
