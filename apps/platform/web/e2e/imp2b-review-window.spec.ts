import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOrAddAddressee, fillDate } from "./support/fields";

// ИМП-2Б (ADR-0034 §3, доски 151–153, 158): «Ждёт проверки» → «Открыть проверку» → окно проверки: строки правятся на месте, три
// отметки, «Похоже / Сравнить», поставщик выбирается из контрагентов, «Создать карточки и цены» → просмотр; шапка заявки
// из разбора; вкладка «Происхождение и история» у карточки. 1512 и 390.
const AWAITING = "c0000000-0000-4000-8000-000000000144";
const REQUEST_DONE = "c0000000-0000-4000-8000-000000000141";
const NO_ACCESS = "c0000000-0000-4000-8000-000000000198";
const NO_DRAFT = "c0000000-0000-4000-8000-000000000199";
const REQUEST_PENDING = "c0000000-0000-4000-8000-000000000145";

/** Страница не шире экрана: горизонтальной прокрутки нет (390 и 1512) */
async function expectNoPageScroll(page: Page, where: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - window.innerWidth",
  );
  expect(overflow, `горизонтальная прокрутка: ${where}`).toBeLessThanOrEqual(0);
}

test.describe("ИМП-2Б: окно проверки импорта", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: из боковой панели в окно проверки, правка, «Сравнить», создание, просмотр`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "registrar@demo.example");
      await spaGoto(page, `/eds/imports?import=${AWAITING}&panel=open`);

      // боковое окно ведёт дальше: «Открыть проверку» — настоящая ссылка в окно проверки
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await panel.getByRole("link", { name: "Открыть проверку" }).click();
      await expect(page).toHaveURL(new RegExp(`/eds/imports\\?review=${AWAITING}`));
      await expect(page.getByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Закрыть — продолжить позже" })).toBeVisible();
      await expect(page.getByText("Уже есть", { exact: true })).toBeVisible();
      await expect(page.getByText("Похоже", { exact: true })).toBeVisible();
      await expect(page.getByText("количество × цена ≠ сумма")).toBeVisible();
      await expectNoViolations(page, `review ${String(width)}`);
      await expectNoPageScroll(page, `review ${String(width)}`);
      await settledScreenshot(page, "review-price");

      // правка на месте: значение сохраняется, предложение становится принятым
      const name = page.getByLabel("Название, строка 4");
      await name.fill("Датчик давления 0–1,6 МПа");
      await name.blur();
      await expect(page.getByText("предложено · принято")).toBeVisible();

      // «Сравнить» — поля строки и карточки, расхождения словом
      await page.getByRole("button", { name: "Сравнить" }).click();
      const compare =
        width === 390
          ? page.getByRole("dialog", { name: "Сравнить" })
          : page.locator("#pf-context-panel");
      await expect(compare.getByText("отличается").first()).toBeVisible();
      // три колонки не режутся и не настраиваются: «В каталоге» видна целиком, «Столбцы» нет
      await expect(
        compare.getByRole("cell", { name: /В каталоге Задвижка клиновая стальная DN100/ }),
      ).toBeVisible();
      await expect(compare.getByRole("button", { name: "Столбцы" })).toBeHidden();
      await expectNoPageScroll(page, `compare ${String(width)}`);
      await expectNoViolations(page, `compare ${String(width)}`);
      await settledScreenshot(page, "review-compare");
      await compare.getByRole("button", { name: "Закрыть" }).last().click();
      await expect(compare).toBeHidden();

      // без поставщика кнопка отвечает словами; поставщик — из контрагентов
      await page.getByRole("button", { name: "Создать карточки и цены" }).click();
      await expect(page.getByText("Выберите поставщика.")).toBeVisible();
      await settledScreenshot(page, "review-supplier-required");
      await chooseOrAddAddressee(page, "Werk Nordlicht GmbH", "Поставщик");
      await fillDate(page.getByLabel("Цены действуют до"), "2026-12-31");
      await page.getByRole("button", { name: "Принять предложенное", exact: true }).click();
      await settledScreenshot(page, "review-ready");
      await page.getByRole("button", { name: "Создать карточки и цены" }).click();
      await expect(page.getByText("Только просмотр: импорт завершён.")).toBeVisible();
      await expect(page.getByRole("button", { name: "Создать карточки и цены" })).toBeHidden();
      await expect(page.getByTestId("import-created-list")).toBeVisible();
      await expect(page.getByRole("link", { name: /Датчик давления/ })).toBeVisible();
      await expectNoPageScroll(page, `review done ${String(width)}`);
      await expectNoViolations(page, `review done ${String(width)}`);
      await settledScreenshot(page, "review-applied");
      // карточка завершённого импорта: проверка открывается, «Не тот тип?» и «Отменить импорт» нет
      await spaGoto(page, `/eds/imports?import=${AWAITING}&panel=open`);
      const doneCard = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(doneCard.getByText("Завершён")).toBeVisible();
      await expect(doneCard.getByRole("link", { name: "Открыть проверку" })).toBeVisible();
      await expect(doneCard.getByText("Не тот тип?")).toBeHidden();
      await expect(doneCard.getByRole("button", { name: "Отменить импорт" })).toBeHidden();
      await expectNoViolations(page, `card done ${String(width)}`);
      await settledScreenshot(page, "card-done");
      await page.goBack();
      // оригинал: справа, а на 390 — отдельная вкладка рядом со строками
      if (width === 390) {
        await page.getByRole("tab", { name: "Оригинал" }).click();
        await expect(page.getByRole("complementary", { name: "Оригинал" })).toBeVisible();
        await expectNoViolations(page, "review original 390");
        await settledScreenshot(page, "review-original");
      }
    });

    test(`на ${String(width)}: нет доступа к разбору и нет окна проверки — простые строки`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "registrar@demo.example");
      await spaGoto(page, `/eds/imports?review=${NO_ACCESS}`);
      await expect(page.getByText("Нет доступа к разбору этого импорта")).toBeVisible();
      await expect(page.getByText("Архив импортов вам не открыт.")).toBeHidden();
      await expect(page.getByRole("button", { name: "Закрыть", exact: true })).toBeVisible();
      await expect(page.getByRole("button", { name: "Закрыть — продолжить позже" })).toBeHidden();
      await expectNoViolations(page, `review no access ${String(width)}`);
      await settledScreenshot(page, "review-no-access");

      await spaGoto(page, `/eds/imports?review=${NO_DRAFT}`);
      await expect(page.getByText("У этого импорта нет окна проверки")).toBeVisible();
      await expect(page.getByText("Нет доступа к разбору этого импорта")).toBeHidden();
      await expect(page.getByRole("button", { name: "Повторить" })).toBeHidden();
      await expect(page.getByRole("link", { name: "Карточка импорта" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Закрыть", exact: true })).toBeVisible();
      await expect(page.getByRole("button", { name: "Закрыть — продолжить позже" })).toBeHidden();
      await expectNoViolations(page, `review no draft ${String(width)}`);
      await settledScreenshot(page, "review-no-draft");
    });

    test(`на ${String(width)}: тип выбран на карточке → «Открыть проверку» → окно`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "registrar@demo.example");
      await page.goto("/eds/imports");
      await page.getByRole("link", { name: /Открыть импорт IMP-\d+-0142/ }).click();
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await panel.getByRole("button", { name: "Прайс поставщика" }).click();
      await expect(panel.getByText("Ждёт проверки")).toBeVisible();
      const open = panel.getByRole("link", { name: "Открыть проверку" });
      await expect(open).toBeVisible();
      await expectNoPageScroll(page, `card open review ${String(width)}`);
      await expectNoViolations(page, `card open review ${String(width)}`);
      await settledScreenshot(page, "card-open-review");
      await open.click();
      await expect(page).toHaveURL(/\/eds\/imports\?review=c0000000-0000-4000-8000-000000000142/);
      await expect(page.getByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();
      await expect(page.getByLabel("Название, строка 1")).toBeVisible();
    });

    test(`на ${String(width)}: заявка в «Ждёт проверки» — строки правятся, применения нет`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "registrar@demo.example");
      await spaGoto(page, `/eds/imports?review=${REQUEST_PENDING}`);
      await expect(page.getByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();
      await expect(page.getByText("несколько похожих")).toBeVisible();
      await expect(page.getByTestId("review-candidates")).toBeVisible();
      await expect(page.getByRole("button", { name: "Создать карточки и цены" })).toBeHidden();
      await expect(page.getByText(/Заявку создаёт кнопка «Разобрать заявку»/)).toBeVisible();
      await expect(page.getByRole("link", { name: "«Разобрать заявку»" })).toHaveAttribute(
        "href",
        "/erp/calc",
      );
      const name = page.getByLabel("Название у клиента, строка 1");
      await name.fill("Насос консольный 50 м³/ч");
      await name.blur();
      await expect(name).toHaveValue("Насос консольный 50 м³/ч");
      await expectNoPageScroll(page, `request pending ${String(width)}`);
      await expectNoViolations(page, `review request pending ${String(width)}`);
      await settledScreenshot(page, "review-request-pending");
    });

    test(`на ${String(width)}: заявка — шапка из разбора и вкладка «Происхождение и история»`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/eds/imports?review=${REQUEST_DONE}`);
      await expect(page.getByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();
      await expect(page.getByText("есть в контрагентах")).toBeVisible();
      await expect(page.getByRole("columnheader", { name: "Название у клиента" })).toBeVisible();
      // созданная заявка — ссылка с номером; «Карточки:» перед каждой строкой нет
      await expect(page.getByRole("link", { name: "ЗВ-2026-021" })).toBeVisible();
      await expectNoPageScroll(page, `review request ${String(width)}`);
      await expectNoViolations(page, `review request ${String(width)}`);
      await settledScreenshot(page, "review-request");

      await spaGoto(page, "/erp/catalog?item=1");
      const drawer = page.getByRole("dialog", { name: /Кабель силовой/ });
      await drawer.getByRole("tab", { name: "Происхождение и история" }).click();
      await expect(drawer.getByText("Заведено до учёта происхождения")).toBeVisible();
      await expect(drawer.getByRole("link", { name: /^Импорт/ }).first()).toBeVisible();
      // значение без происхождения помечено только «Заведено до учёта происхождения»
      const legacy = drawer.getByRole("row").filter({ hasText: "854449" });
      await expect(legacy.getByText("Заведено до учёта происхождения")).toBeVisible();
      await expect(legacy.getByText("введено вручную")).toBeHidden();
      await expectNoPageScroll(page, `provenance ${String(width)}`);
      await expectNoViolations(page, `provenance ${String(width)}`);
      await settledScreenshot(page, "card-provenance");
    });
  }
});
