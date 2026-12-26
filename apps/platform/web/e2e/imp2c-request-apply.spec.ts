import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ИМП-2В (ADR-0034 §3, ADR-0028): заявка из письма — клиент выбирается из найденных, человек берётся из записей компании,
// единица строки — код справочника, срок принимается человеком, «Создать заявку» → просмотр со ссылкой на заявку. 1512 и 390.
const REQUEST_PENDING = "c0000000-0000-4000-8000-000000000145";

async function expectNoPageScroll(page: Page, where: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - window.innerWidth",
  );
  expect(overflow, `горизонтальная прокрутка: ${where}`).toBeLessThanOrEqual(0);
}

test.describe("ИМП-2В: создание заявки из импорта", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: клиент из найденных, единица, «Создать заявку», просмотр со ссылкой`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "registrar@demo.example");
      await spaGoto(page, `/eds/imports?review=${REQUEST_PENDING}`);
      await expect(page.getByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();

      // без клиента создать нельзя, причина словами; клиент выбирается из найденных, а не вписывается
      await expect(page.getByRole("button", { name: "Создать заявку" })).toBeDisabled();
      await expect(
        page.getByText("Выберите компанию заявки: из найденных или из контрагентов."),
      ).toBeVisible();
      await expectNoPageScroll(page, `request no client ${String(width)}`);
      await expectNoViolations(page, `request no client ${String(width)}`);
      await settledScreenshot(page, "request-no-client");

      await page.getByRole("button", { name: "Выбрать: ООО «Демо-Монтаж»" }).click();
      // человек — тот же, что уже есть у компании: не новая запись из текста письма
      await expect(page.getByText("Анвар Демов, Начальник снабжения")).toBeVisible();

      // «Нужно к» предложено разбором: в заявку идёт только принятое
      await page.getByRole("button", { name: /Принять срок/ }).click();
      // единицы нет в справочнике — заявка закрыта, пока строка не получила код
      await expect(page.getByText("в документе: пар")).toBeVisible();
      await expect(page.getByRole("button", { name: "Создать заявку" })).toBeDisabled();
      // вторая строка — предложение модели: пока оно не принято, заявка закрыта с подсказкой
      await expect(page.getByText("Примите предложенные строки.")).toBeVisible();
      await page.getByRole("button", { name: "Принять предложенное", exact: true }).click();
      await page.getByRole("combobox", { name: "Ед., строка 3" }).click();
      await page.getByTitle("компл.").click();
      await expectNoPageScroll(page, `request ready ${String(width)}`);
      await expectNoViolations(page, `request ready ${String(width)}`);
      await settledScreenshot(page, "request-ready");

      await page.getByRole("button", { name: "Создать заявку" }).click();
      // делопроизводитель без «Расчёта»: номер читается, ссылки в закрытый раздел нет
      await expect(page.getByText(/^ZV-\d/).first()).toBeVisible();
      await expect(page.getByRole("link", { name: /Открыть заявку/ })).toHaveCount(0);
      await expect(page.getByTestId("ref-who")).toContainText("Это могут: ");
      await expect(page.getByRole("button", { name: "Создать заявку" })).toBeHidden();
      await expect(page.getByRole("button", { name: "Отменить созданное" })).toBeHidden();
      await expectNoPageScroll(page, `request applied ${String(width)}`);
      await expectNoViolations(page, `request applied ${String(width)}`);
      await settledScreenshot(page, "request-applied");
    });
  }
});
