import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOrAddAddressee, fillDate } from "./support/fields";

// IMP-UNDO (ADR-0034 §2): «Отменить созданное» доходит до реестра. Применили импорт в окне проверки → в архиве «Завершён» и
// «Создано»; отменили → окно «импорт отменён», а карточка и архив — «Отменён» без ссылок на удалённое. 1512 и 390.
const AWAITING = "c0000000-0000-4000-8000-000000000144";

test.describe("IMP-UNDO: отмена созданного в реестре импорта", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: после «Отменить созданное» карточка импорта — «Отменён», «Создано» нет`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "all@demo.example"); // отмена прайса — у держателя склада (erp.stock); карточку реестра видит держатель архива
      await spaGoto(page, `/eds/imports?review=${AWAITING}`);
      await expect(page.getByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();
      await chooseOrAddAddressee(page, "Werk Nordlicht GmbH", "Поставщик");
      await fillDate(page.getByLabel("Цены действуют до"), "2026-12-31");
      await page.getByRole("button", { name: "Принять предложенное", exact: true }).click();
      await page.getByRole("button", { name: "Создать карточки и цены" }).click();
      await expect(page.getByText("Только просмотр: импорт завершён.")).toBeVisible();

      // карточка импорта до отмены: «Завершён» и «Создано»
      await spaGoto(page, `/eds/imports?import=${AWAITING}&panel=open`);
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByText("Завершён")).toBeVisible();
      await expect(panel.getByTestId("import-created-list")).toBeVisible();
      await settledScreenshot(page, "card-before-cancel");

      // отмена в окне проверки
      await spaGoto(page, `/eds/imports?review=${AWAITING}`);
      await page.getByRole("button", { name: "Отменить созданное" }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Отменить созданное" }).click();
      await expect(page.getByText("Только просмотр: импорт отменён.")).toBeVisible();
      await expectNoViolations(page, `review cancelled ${String(width)}`);
      await settledScreenshot(page, "review-cancelled");

      // реестр узнал: «Отменён», ссылок на удалённые карточки нет
      await spaGoto(page, `/eds/imports?import=${AWAITING}&panel=open`);
      await expect(panel.getByText("Отменён")).toBeVisible();
      await expect(panel.getByTestId("import-created-list")).toHaveCount(0);
      await expect(panel.getByText("Завершён")).toHaveCount(0);
      await expectNoViolations(page, `card cancelled ${String(width)}`);
      await settledScreenshot(page, "card-after-cancel");
    });

    test(`на ${String(width)}: вкладка «Происхождение»: справочники словами, «Артикул поставщика», имя утвердившего`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/erp/catalog?item=1");
      const drawer = page.getByRole("dialog", { name: /Кабель силовой/ });
      await drawer.getByRole("tab", { name: "Происхождение и история" }).click();
      await expect(drawer.getByRole("row").filter({ hasText: "Артикул поставщика" })).toBeVisible();
      await expect(
        drawer.getByRole("row").filter({ hasText: "Единица" }).getByText("шт"),
      ).toBeVisible();
      await expect(drawer.getByText("(PCS)")).toHaveCount(0);
      await expect(drawer.getByText("Анна Каримова").first()).toBeVisible();
      await expectNoViolations(page, `provenance ${String(width)}`);
      await settledScreenshot(page, "card-provenance");
    });
  }
});
