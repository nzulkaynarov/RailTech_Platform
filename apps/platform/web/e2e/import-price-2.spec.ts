import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// IMPORT-PRICE-2 (ADR-0034): прежняя вкладка «Загрузка прайса» (`/erp/catalog?part=import`) удалена и ведёт в общее окно
// «Импорт»; в проверке и в итоге прайса есть блок «Изменится в карточках: N» — «карточка · поле · было → стало». MSW, без
// бэкенда. Снимки 1440 и 390 — docs/screens/import-price-2/.

const AWAITING = "c0000000-0000-4000-8000-000000000144";

test.describe("IMPORT-PRICE-2: прайс только через окно «Импорт»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 390]) {
    test(`на ${String(width)}: старый адрес ведёт в окно «Импорт», проверка и итог называют изменения в карточках`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "supply@demo.example");

      await spaGoto(page, "/erp/catalog?part=import");
      await expect(page).toHaveURL(/\/erp\/catalog\?import=price$/);
      const dialog = page.getByRole("dialog", { name: "Импорт" });
      await expect(dialog.getByRole("button", { name: "Скачать шаблон xlsx" })).toBeVisible();
      await expect(page.getByRole("heading", { level: 1, name: "Загрузка прайса" })).toHaveCount(0);
      await expectNoViolations(page, `окно после перехода со старого адреса ${String(width)}`);
      await settledScreenshot(page, "redirect-window");

      // проверка до записи: поставщик выбран — до открытия окна: уже открытое окно тот же адрес не перечитывает
      await page.evaluate(async (id) => {
        await fetch(`/api/v1/erp/imports/${id}/header`, {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ supplier_company_id: 5, valid_from: null, valid_until: null }),
        });
      }, AWAITING);
      await spaGoto(page, `/eds/imports?review=${AWAITING}`);
      const checked = page.getByTestId("price-report-check");
      await expect(checked).toContainText("Изменится в карточках: 2");
      const list = checked.getByTestId("card-changes");
      await expect(list.getByRole("listitem")).toHaveCount(2);
      await expect(list.getByRole("listitem").first()).toContainText(
        "Хомут кабельный 200 мм HK-200 · Наименование · было Реле РП-21 → стало Реле промежуточное РП-21",
      );
      await checked.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `проверка ${String(width)}`);
      await settledScreenshot(page, "check-changes");

      await page.getByRole("button", { name: /Создать карточки и цены$/ }).click();
      const done = page.getByTestId("price-report-done");
      await expect(done).toContainText("Ждут решения в карточках: 2");
      await expect(done.getByTestId("card-changes").getByRole("listitem")).toHaveCount(2);
      await done.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `итог ${String(width)}`);
      await settledScreenshot(page, "done-changes");
      const overflow = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth",
      );
      expect(overflow).toBeLessThanOrEqual(0);

      // путь от итога к решению: название ведёт в карточку позиции, где изменение ждёт решения
      await expect(
        done.getByRole("link", { name: "Открыть позиции на одобрении" }),
      ).toHaveAttribute("href", "/erp/catalog?part=items&proposals=pending");
      await done.getByRole("link", { name: "Хомут кабельный 200 мм" }).click();
      await expect(page).toHaveURL(/\/erp\/catalog\?item=8$/);
      await expect(page.getByRole("dialog", { name: "Хомут кабельный 200 мм" })).toBeVisible();
    });
  }
});
