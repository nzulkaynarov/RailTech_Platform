import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ИМП-2Г: заявка из импорта доходит до работы. В «Заявках» она есть и до резолюции директора (без срока), карточка показывает
// строки; в реестре и карточке импорта — ссылка «Открыть заявку …»; шапка просмотра — без «предложено» и с подписями вместо
// кодов; «Создать заявку» закрыта, пока предложенные строки не приняты. 1512 и 390.
const REQUEST_DONE = "c0000000-0000-4000-8000-000000000141";
const REQUEST_PENDING = "c0000000-0000-4000-8000-000000000145";
const WAITING = "ЗВ-2026-120";

async function expectNoPageScroll(page: Page, where: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - window.innerWidth",
  );
  expect(overflow, `горизонтальная прокрутка: ${where}`).toBeLessThanOrEqual(0);
}

test.describe("ИМП-2Г: заявка из импорта доходит до работы", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    const size = { width, height: width === 390 ? 844 : 982 };

    test(`на ${String(width)}: заявка без расчёта в «Заявках», карточка со строками`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/erp/requests");
      await expect(page.getByRole("heading", { level: 1, name: "Заявки" })).toBeVisible();
      const open = page.getByRole("link", { name: `Открыть расчёт по заявке ${WAITING}` });
      await expect(open).toBeVisible();
      await expect(page.getByText("ждёт резолюции").first()).toBeVisible();
      await expectNoPageScroll(page, `requests list ${String(width)}`);
      await expectNoViolations(page, `requests list ${String(width)}`);
      await settledScreenshot(page, "imp2d-requests-list");

      await spaGoto(page, `/erp/calc/${encodeURIComponent(WAITING)}`);
      const lines = page.getByTestId("request-card-lines");
      await expect(lines).toContainText("Насос центробежный Н65");
      await expect(lines).toContainText("Муфта соединительная · 10 шт.");
      await expectNoPageScroll(page, `request card ${String(width)}`);
      await expectNoViolations(page, `request card ${String(width)}`);
      await settledScreenshot(page, "imp2d-request-card");
    });

    test(`на ${String(width)}: реестр и карточка импорта — ссылка на заявку; просмотр — шапка словами`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "registrar@demo.example");
      await spaGoto(page, "/eds/imports");
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      // узкий экран: столбец «Создано» свёрнут, ссылка — в карточке импорта
      if (width > 600) {
        // делопроизводитель без «Расчёта»: номер читается, ссылки в закрытый раздел нет
        await expect(
          page.getByTestId("import-open-request").filter({ hasText: "ЗВ-2026-021" }).first(),
        ).toBeVisible();
        await expect(page.getByRole("link", { name: /Открыть заявку/ })).toHaveCount(0);
        await expectNoPageScroll(page, `imports registry ${String(width)}`);
        await expectNoViolations(page, `imports registry ${String(width)}`);
        await settledScreenshot(page, "imp2d-registry-link");
      }

      await spaGoto(page, `/eds/imports?import=${REQUEST_DONE}&panel=open`);
      await expect(page.getByTestId("import-open-request").last()).toContainText(
        "ЗВ-2026-021 · ООО «Демо-Монтаж»",
      );
      await expectNoPageScroll(page, `import card ${String(width)}`);
      await expectNoViolations(page, `import card ${String(width)}`);
      await settledScreenshot(page, "imp2d-import-card");

      await spaGoto(page, `/eds/imports?review=${REQUEST_DONE}`);
      const head = page.getByRole("region", { name: "Шапка документа" });
      await expect(head.getByText("Заявка", { exact: true })).toBeVisible();
      await expect(head.getByText("Узбекистан")).toBeVisible();
      await expect(head.getByText(/предложено/)).toBeHidden();
      await expectNoPageScroll(page, `review view ${String(width)}`);
      await expectNoViolations(page, `review view ${String(width)}`);
      await settledScreenshot(page, "imp2d-review-view");
    });

    test(`на ${String(width)}: «Создать заявку» закрыта, пока предложенные строки не приняты`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "registrar@demo.example");
      await spaGoto(page, `/eds/imports?review=${REQUEST_PENDING}`);
      await page.getByRole("button", { name: "Выбрать: ООО «Демо-Монтаж»" }).click();
      await expect(page.getByTestId("request-need-accept")).toHaveText(
        "Примите предложенные строки.",
      );
      await expect(page.getByRole("button", { name: "Создать заявку" })).toBeDisabled();
      await expectNoPageScroll(page, `need accept ${String(width)}`);
      await expectNoViolations(page, `need accept ${String(width)}`);
      await settledScreenshot(page, "imp2d-need-accept");
    });
  }
});
