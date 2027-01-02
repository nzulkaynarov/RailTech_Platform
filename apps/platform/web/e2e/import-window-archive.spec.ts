import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ИМП-1г (ADR-0034): «+» → «Импорт документа», окно «Импорт», архив «Документы → Импорт» с боковым окном.
const PRICE = { name: "Прайс насосы, декабрь (новый).xlsx", mimeType: "application/vnd.ms-excel" };

async function upload(page: import("@playwright/test").Page) {
  await page.locator('input[type="file"]').setInputFiles({
    name: PRICE.name,
    mimeType: PRICE.mimeType,
    buffer: Buffer.from("demo price list"),
  });
}

test.describe("Импорт документа", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: «+» → окно «Импорт» → номер и состояние → строка архива и боковое окно`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "registrar@demo.example");
      if (width === 390) await page.getByRole("button", { name: "Меню" }).click();
      await page.getByRole("button", { name: "Создать", exact: true }).click();
      const create = page.getByRole("dialog", { name: "Создать" });
      await expect(create.getByRole("button", { name: /^Импорт документа/ })).toBeVisible();
      await expectNoViolations(page, `create ${String(width)}`);
      await settledScreenshot(page, "import-menu");

      await create.getByRole("button", { name: /^Импорт документа/ }).click();
      const window = page.getByRole("dialog", { name: "Импорт" });
      await expect(window.getByText("Перетащите файл или письмо сюда")).toBeVisible();
      await expect(window.locator("button", { hasText: "Выбрать файл" })).toHaveClass(
        /ant-btn-primary/,
      );
      await expect(window.getByText(/^Ждут проверки: \d+$/)).toBeVisible();
      await expectNoViolations(page, `window ${String(width)}`);
      await settledScreenshot(page, "import-window");

      await upload(page);
      // один заголовок: номер стоит в названии окна
      await expect(page.getByRole("dialog", { name: /^Импорт IMP-\d{4}-\d{4}$/ })).toBeVisible();
      await expect(window.getByText(PRICE.name)).toBeVisible();
      await expect(window.getByText("Разбирается")).toBeVisible();
      await expectNoViolations(page, `window uploaded ${String(width)}`);
      await settledScreenshot(page, "import-window-uploaded");

      // тот же файл ещё раз: подсказка о повторе, второй номер получен
      await window.getByRole("button", { name: "Загрузить ещё" }).click();
      await upload(page);
      await expect(window.getByText(/Этот файл уже импортирован: IMP-\d{4}-\d{4}/)).toBeVisible();
      await window.getByRole("link", { name: "Открыть в архиве" }).click();

      await expect(page).toHaveURL(/\/eds\/imports\?import=[0-9a-f-]{36}/);
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      await expect(page.getByRole("tab", { name: /^Ждут проверки \d+$/ })).toBeVisible();
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByRole("button", { name: "Скачать исходный файл" })).toBeVisible();
      await expect(panel.getByRole("button", { name: "Отменить импорт" })).toBeVisible();
      await expect(panel.getByText(/^Вы/)).toBeVisible();
      await expectNoViolations(page, `panel ${String(width)}`);
      await settledScreenshot(page, "import-panel");
      if (width === 390) {
        // на телефоне карточка закрывает экран: крестик в шапке и «Назад» к списку
        await expect(panel.getByRole("button", { name: "Закрыть" })).toBeVisible();
        await panel.getByRole("button", { name: "Назад" }).click();
        await expect(page.getByRole("button", { name: "Скачать исходный файл" })).toBeHidden();
        await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      }
    });

    test(`на ${String(width)}: архив — виды, поиск, строки с состояниями и причиной`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "registrar@demo.example");
      if (width === 390) {
        await page.goto("/eds/imports");
      } else {
        // пункт «Импорт» подменю «Документов» со счётчиком своих импортов на проверке
        await page
          .getByRole("link", { name: /^Документы/ })
          .first()
          .click();
        // Только панель разделов: всплывающее меню под курсором живёт доли секунды и называет пункт иначе
        const sections = page.getByRole("navigation", { name: "Разделы модуля" });
        const imports = sections.getByRole("link", { name: "Импорт 1, требует действия" });
        await expect(imports).toBeVisible();
        await imports.click();
      }
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      if (width !== 390) {
        await expect(page).toHaveURL(/view=mine_waiting/);
        await page.getByRole("tab", { name: "Все 8" }).click();
      }
      await expect(page).toHaveURL(/\/eds\/imports$/);
      await expect(page.getByText("файл не удалось прочитать")).toBeVisible();
      await expect(page.getByRole("tab", { name: "Все 8" })).toBeVisible();
      await expectNoViolations(page, `archive ${String(width)}`);
      await settledScreenshot(page, "import-archive");

      await page.getByRole("tab", { name: /^Ждут проверки/ }).click();
      await expect(page.getByRole("link", { name: /Открыть импорт/ })).toHaveCount(2);
    });
  }
});
