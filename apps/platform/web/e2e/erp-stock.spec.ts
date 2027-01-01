import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import {
  loginAndWait,
  openAvatarMenu,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
  companyYear,
} from "./support/app";
import { chooseOption, chooseOrAddAddressee, fillDate } from "./support/fields";

// Склад и закупки на MSW (D2-2, SPEC-v3 §7.4): сценарий снабженца целиком — резерв строки из расчёта и «Запросить цену у
// партнёра» (письмо в журнале) → заказ партнёру ЗП: черновик → отправлен (письмо) → подтверждён → приёмка частичная и
// полная (остаток растёт) → отгрузка по проекту уменьшает резерв; просроченный заказ — в «Моих задачах»; роль без раздела
// «Склад» доступа не имеет; axe (WCAG 2.1 AA); на 390 px — карточки вместо таблиц (@mobile).
const YEAR = String(companyYear());
const OVERDUE = `ЗП-${YEAR}-029`;
const NEW_ORDER = `ЗП-${YEAR}-030`;
const NUMBER = "ЗВ-2026-097";
const RAIL = "Насос центробежный Н65 марки 1/11";
const DRIVE = "Привод задвижки электромеханический ЭП-6М";

async function expectNoViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

/** «История» заказа — вкладка бокового окна карточки (ЕД-7): открываем её и отдаём журнал. */
async function orderHistory(page: Page) {
  const side = page.locator("#pf-context-panel");
  await side.getByRole("tab", { name: "История" }).click();
  return side.getByRole("list", { name: "Журнал заказа" });
}

async function signOut(page: Page): Promise<void> {
  await openAvatarMenu(page);
  await page.getByRole("menuitem", { name: "Выйти" }).click();
  await expect(page).toHaveURL(/\/login/);
}

function line(page: Page, name: string) {
  return page.getByRole("row").filter({ has: page.getByText(name, { exact: true }) });
}

function stockRow(page: Page, name: string) {
  return page
    .getByRole("table", { name: "Остатки и резервы по номенклатуре" })
    .getByRole("row")
    .filter({ has: page.getByRole("button", { name: `Открыть товар «${name}»` }) });
}

test.describe("Склад и закупки: снабженец", () => {
  test.skip(({ isMobile }) => isMobile, "сценарий на десктопе; телефон — блок @mobile");

  test("резерв из расчёта и запрос цены → заказ ЗП → приёмка → отгрузка по проекту", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1512, height: 982 });
    await loginAndWait(page, "supply@demo.example");

    // Расчёт: колонка «Склад» — ячейка, свободное, резерв; «Зарезервировать» и «Запросить цену у партнёра».
    await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
    ).toBeVisible();
    await expect(line(page, DRIVE).getByText("Ячейка B-04-1")).toBeVisible();
    await expect(line(page, DRIVE).getByText("Свободно · 6")).toBeVisible();
    await line(page, DRIVE)
      .getByRole("button", { name: `Зарезервировать 4 для «${DRIVE}»` })
      .click();
    await expect(line(page, DRIVE).getByText("Резерв · 4")).toBeVisible();
    await expect(line(page, DRIVE).getByText("Свободно · 2")).toBeVisible();
    await line(page, RAIL)
      .getByRole("button", { name: `Зарезервировать 1 для «${RAIL}»` })
      .click();
    await expect(line(page, RAIL).getByText("Резерв · 1")).toBeVisible();

    await page.getByRole("button", { name: "Запросить цену у партнёра" }).click();
    // форма в боковом окне (§4.1a)
    const request = page.getByRole("region", { name: `Запросить цену у партнёра · ${NUMBER}` });
    await chooseOrAddAddressee(page, "ООО «Вымышленная Сталь»", "Партнёр");
    await settledScreenshot(page, "calc-price-request");
    await request.getByRole("button", { name: "Отправить запрос" }).click();
    await expect(
      page.getByText("Запрос цены создан. Итог письма — в журнале запросов."),
    ).toBeVisible();
    const journal = page.getByRole("list", { name: "Запросы цены у партнёров" });
    await expect(journal.getByText("Ждёт ответа")).toBeVisible();
    await expect(journal.getByText(/Демо Снабженцев → sales@steel\.example/)).toBeVisible();
    await settledScreenshot(page, "calc-stock");
    await journal.scrollIntoViewIfNeeded();
    await settledScreenshot(page, "calc-price-journal");
    await expectNoViolations(page, "расчёт: склад и запрос цены");

    // Склад · остатки и резервы.
    await spaGoto(page, "/erp/stock");
    await expect(page.getByRole("heading", { level: 1, name: "Склад" })).toBeVisible();
    await expect(stockRow(page, DRIVE).getByText("Свободно · 2")).toBeVisible();
    await expect(stockRow(page, "Фланец крепёжный КБ-65").getByText("+30")).toBeVisible();
    await settledScreenshot(page, "stock-balances");
    await expectNoViolations(page, "остатки и резервы");

    // Заказы партнёрам: просроченный ЗП виден, новый — черновик → отправлен → подтверждён.
    await spaGoto(page, "/erp/stock?view=orders");
    await expect(page.getByRole("heading", { level: 1, name: "Закупки" })).toBeVisible();
    const overdueRow = page.getByRole("row").filter({ hasText: OVERDUE });
    await expect(overdueRow.getByText("Просрочен · 3 дн.")).toBeVisible();
    await settledScreenshot(page, "stock-orders");
    await expectNoViolations(page, "заказы партнёрам");
    // новый заказ — страница с секциями (platform-frontend.md §4.1a)
    await page.getByRole("link", { name: "Создать заказ" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: "Новый заказ партнёру" }),
    ).toBeVisible();
    const create = page.getByRole("main");
    await chooseOrAddAddressee(page, "ООО «Вымышленная Сталь»", "Партнёр");
    await create.getByRole("button", { name: /^Строки/, expanded: false }).click();
    const product = create.getByRole("combobox", { name: "Товар, строка 1" });
    await product.click();
    await product.pressSequentially("насос");
    await page.getByTitle(/Насос центробежный Н65 марки 1\/11/).click();
    await create.getByRole("spinbutton", { name: "Количество, строка 1" }).fill("4");
    // СЦ-10: без цены и ожидаемой даты заказ партнёру не уходит.
    await create.getByRole("textbox", { name: "Цена партнёра за единицу, строка 1" }).fill("250");
    await fillDate(create.getByLabel("Ожидаемая дата"), "2099-01-10");
    // СЦ-10: внутреннее примечание остаётся у снабжения, партнёру уходит только комментарий
    await create.getByLabel("Внутреннее примечание").fill("Под проект клиента");
    await create.getByLabel("Комментарий партнёру").fill("Отгрузка до станции Сергели");
    await settledScreenshot(page, "order-create-notes");
    await expectNoViolations(page, "новый заказ: примечание и комментарий партнёру");
    await create.getByRole("button", { name: "Создать черновик" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${NEW_ORDER}` }),
    ).toBeVisible();
    await expect(page.getByText("Отгрузка до станции Сергели")).toBeVisible();
    await expect(page.getByRole("button", { name: "Принять товар" })).toHaveCount(0);
    await settledScreenshot(page, "order-draft");
    await page.getByRole("button", { name: "Отправить партнёру" }).click();
    const send = page.getByRole("dialog", { name: `Отправить заказ ${NEW_ORDER} партнёру` });
    await send.getByRole("button", { name: "Отправить письмо" }).click();
    await expect(
      page.getByText(/^Заказ оформлен\. Итог письма партнёру — в карточке заказа/),
    ).toBeVisible();
    await expect(
      (await orderHistory(page)).getByText("Заказ оформлен, письмо партнёру в очереди"),
    ).toBeVisible();
    await page.getByRole("button", { name: "Партнёр подтвердил" }).click();
    const confirm = page.getByRole("dialog", { name: `Партнёр подтвердил заказ ${NEW_ORDER}` });
    await fillDate(confirm.getByLabel("Подтверждённая дата поставки"), "2099-01-15");
    await chooseOption(confirm.getByLabel(/Как партнёр/), "телефон");
    await confirm.getByRole("textbox", { name: "Кто у партнёра" }).fill("Иванов И.");
    await confirm.getByRole("button", { name: "Подтвердить" }).click();
    await expect(page.getByRole("button", { name: "Принять товар" })).toBeVisible();
    await settledScreenshot(page, "order-confirmed");
    await (await orderHistory(page)).waitFor();
    await settledScreenshot(page, "order-history");
    await expectNoViolations(page, "карточка заказа");

    // Приёмка частичная, затем полная: остаток склада растёт.
    await page.getByRole("button", { name: "Принять товар" }).click();
    const receive = page.getByRole("dialog", { name: `Принять товар по заказу ${NEW_ORDER}` });
    await receive.getByRole("spinbutton", { name: /Принять/ }).fill("3");
    await receive.getByRole("textbox", { name: /Ячейка для/ }).fill("A-03-2");
    await receive.getByRole("button", { name: "Принять" }).click();
    await expect(page.getByText("Товар принят")).toBeVisible();
    await expect((await orderHistory(page)).getByText("Принят товар")).toBeVisible();
    await page.getByRole("button", { name: "Принять товар" }).click();
    await receive.getByRole("textbox", { name: /Ячейка для/ }).fill("A-03-2");
    await receive.getByRole("button", { name: "Принять" }).click();
    await expect(page.getByRole("button", { name: "Принять товар" })).toHaveCount(0);
    await expect((await orderHistory(page)).getByText("Заказ получен целиком")).toBeVisible();
    await spaGoto(page, "/erp/stock");
    await expect(stockRow(page, RAIL).getByText("A-03-2: 5")).toBeVisible();
    await expect(stockRow(page, RAIL).getByText("Свободно · 4")).toBeVisible();

    // Приёмка: ждут товара строки подтверждённого просроченного заказа.
    await page.getByRole("tab", { name: "Приёмка" }).click();
    await expect(
      page.getByRole("row").filter({ hasText: OVERDUE }).getByText("Просрочен"),
    ).toBeVisible();
    await settledScreenshot(page, "stock-receipts");
    await expectNoViolations(page, "приёмка");

    // Отгрузка по проекту: накладная ОТГ, резерв проекта уменьшается.
    await page.getByRole("tab", { name: "Отгрузки" }).click();
    await page.getByRole("searchbox", { name: "Номер проекта" }).fill("ПР-2026-099");
    await page.getByRole("button", { name: "Найти резервы" }).click();
    await page.getByRole("spinbutton", { name: "Отгрузить, «Фланец крепёжный КБ-65»" }).fill("8");
    await page.getByLabel("Трек-номер").fill("TRK-100");
    await settledScreenshot(page, "stock-shipments");
    await page.getByRole("button", { name: "Отгрузить" }).click();
    await expect(page.getByText(/Отгружено, накладная ОТГ-\d{4}-001/)).toBeVisible();
    await expect(page.getByText("в резерве 12 из 20")).toBeVisible();
    await expectNoViolations(page, "отгрузки");
  });

  test("ЕД-7: форма нового заказа — окно само не открывается, заглушки «Сведений нет» нет", async ({
    page,
  }) => {
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/erp/stock/new");
    await expect(
      page.getByRole("heading", { level: 1, name: "Новый заказ партнёру" }),
    ).toBeVisible();
    await expect(page.locator("#pf-context-panel")).toBeHidden();
    await expect(page.getByText("Сведений нет")).toHaveCount(0);

    // WIDE-1: шаг «Строки» с двумя строками меряется на широких окнах (кнопка удаления строки)
    for (const [width, height] of [
      [1512, 900],
      [1920, 1080],
    ] as const) {
      await page.setViewportSize({ width, height });
      await spaGoto(page, "/erp/stock");
      await spaGoto(page, "/erp/stock/new");
      await page.getByRole("button", { name: "Изменить" }).first().click();
      await page.getByRole("button", { name: "Добавить строку" }).click();
      await expect(page.getByRole("button", { name: "Убрать строку 2" })).toBeVisible();
      await settledScreenshot(page, "order-new-lines");
    }
  });

  test("просроченный заказ — в «Моих задачах» и ведёт на карточку заказа", async ({ page }) => {
    await loginAndWait(page, "supply@demo.example");
    const row = page.getByRole("link", { name: new RegExp(`Просрочен заказ ${OVERDUE}`) });
    await expect(row).toBeVisible();
    await settledScreenshot(page, "queue-overdue");
    await expectNoViolations(page, "Задачи с просроченным заказом");
    await row.click();
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${OVERDUE}` }),
    ).toBeVisible();
    await expect(page.getByText(/просрочка 3\sдн\./)).toBeVisible();
    await expect(page.getByRole("tab", { name: "Сведения" })).toBeVisible();
    await settledScreenshot(page, "order-overdue");
    await expectNoViolations(page, "карточка просроченного заказа");
  });

  test("просроченный заказ получает новую ожидаемую дату (ORDER-DATE-1)", async ({ page }) => {
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    const shot = async (name: string) => {
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/${name}.png` });
    };
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/erp/stock/${encodeURIComponent(OVERDUE)}`);
    const change = page.getByRole("button", { name: "Изменить ожидаемую дату" });
    await expect(page.getByText(/просрочка 3\sдн\./)).toBeVisible();
    for (const width of [1920, 1512, 1280, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await expect(change).toBeVisible();
      await shot(`order-overdue-${String(width)}`);
      await expectNoViolations(page, `просроченный заказ, ${String(width)} px`);
    }
    const next = new Date(Date.now() + 14 * 86_400_000).toISOString().slice(0, 10);
    for (const width of [390, 1920, 1280, 1512]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await change.click();
      const sheet = page.getByRole("dialog");
      await fillDate(sheet.getByLabel("Новая дата"), next);
      await sheet
        .getByRole("textbox", { name: "Причина" })
        .fill("Партнёр сообщил по телефону: задержка производства");
      await shot(`sheet-${String(width)}`);
      await expectNoViolations(page, `новая дата, ${String(width)} px`);
      if (width !== 1512) {
        await sheet.getByRole("button", { name: "Отмена" }).click();
        await page.getByRole("button", { name: "Выйти без сохранения" }).click();
        await expect(page.getByRole("dialog")).toHaveCount(0);
      }
    }
    await page.getByRole("dialog").getByRole("button", { name: "Изменить дату" }).click();
    await expect(page.getByText(/просрочка/)).toHaveCount(0);
    await expect(change).toBeVisible();
    await shot("order-rescheduled-1512");
    const history = await orderHistory(page);
    await expect(history.getByText(/задержка производства/)).toBeVisible();
    await shot("order-history-1512");
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(change).toBeVisible();
    await shot("order-rescheduled-390");

    // такой черновик заводит система при принятии КП; в демо-данных его нет — делаем из существующего заказа
    await page.evaluate((number) => {
      const key = "rt-pf-mock-stock-v1";
      const state = JSON.parse(window.localStorage.getItem(key) ?? "null") as {
        orders: Record<string, unknown>[];
      };
      const order = state.orders.find((o) => o["number"] === number);
      Object.assign(order ?? {}, { status: "draft", supplierId: 0, expectedDate: null });
      window.localStorage.setItem(key, JSON.stringify(state));
    }, OVERDUE);
    await page.reload();
    await page.setViewportSize({ width: 1512, height: 900 });
    await expect(page.getByText(/кнопка «Выбрать поставщика»/)).toBeVisible();
    for (const width of [1920, 1512, 1280, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/draft-no-supplier-${String(width)}.png` });
      await expectNoViolations(page, `черновик без поставщика, ${String(width)} px`);
    }
    // строка в «Задачах» называет тот же шаг, что и карточка, и на кнопке тоже
    await page.setViewportSize({ width: 1512, height: 900 });
    await spaGoto(page, "/dashboard/queue");
    const row = page
      .getByRole("listitem")
      .filter({ hasText: `Выбрать поставщика для заказа ${OVERDUE}` });
    await expect(row.getByText("Выбрать поставщика", { exact: true })).toBeVisible();
    for (const width of [1512, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await row.scrollIntoViewIfNeeded();
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/queue-no-supplier-${String(width)}.png` });
      await expectNoViolations(page, `«Задачи», черновик без поставщика, ${String(width)} px`);
    }
  });

  test("СЦ-9: строки снабжения по проекту в «Моих задачах» открывают экраны с предзаполнением", async ({
    page,
  }) => {
    const project = "ПР-2026-099";
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    await loginAndWait(page, "supply@demo.example");
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(
        page.getByRole("link", { name: new RegExp(`Заказать недостающее по ${project}`) }),
      ).toBeVisible();
      await expect(
        page.getByRole("link", { name: new RegExp(`Отгрузить товар по ${project}`) }),
      ).toBeVisible();
      if (dir) await page.screenshot({ path: `${dir}/queue-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, `Задачи снабженца, ${String(width)} px`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await page
      .getByRole("link", { name: new RegExp(`Заказать недостающее по ${project}`) })
      .click();
    await expect(page).toHaveURL(/\/erp\/stock\/new\?mode=shortage&request=/);
    await expect(page.getByRole("radio", { name: "На дефицит заявки" })).toBeChecked();
    await expect(page.getByRole("textbox", { name: "Номер заявки или проекта" })).toHaveValue(
      project,
    );
    await spaGoto(page, "/dashboard/queue");
    await page.getByRole("link", { name: new RegExp(`Отгрузить товар по ${project}`) }).click();
    await expect(page).toHaveURL(/view=shipments&request=/);
    await expect(page.getByRole("searchbox", { name: "Номер проекта" })).toHaveValue(project);
    await expect(
      page.getByRole("spinbutton", { name: /Отгрузить, «Фланец крепёжный КБ-65»/ }),
    ).toBeVisible();
  });

  test("роли: менеджер читает склад без действий; администратору раздел «Склад» не положен", async ({
    page,
  }) => {
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/erp/stock?view=orders");
    await expect(page.getByRole("heading", { level: 1, name: "Закупки" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Создать заказ" })).toHaveCount(0);
    await expect(
      page.getByRole("link", { name: new RegExp(`Просрочен заказ ${OVERDUE}`) }),
    ).toHaveCount(0);
    await signOut(page);

    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/erp/stock");
    await expect(page.getByRole("heading", { level: 1, name: "Склад" })).toHaveCount(0);
    await expect(page.getByText(/не положен|нет доступа/i).first()).toBeVisible();
    await expectNoViolations(page, "экран «нет доступа» к складу");
  });
});

test.describe("Склад на телефоне @mobile", () => {
  test.skip(({ isMobile }) => !isMobile, "только проект mobile (390 px)");

  test("@mobile остатки, заказы, карточка ЗП и приёмка — карточками", async ({ page }) => {
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/erp/stock");
    await expect(page.getByRole("heading", { level: 1, name: "Склад" })).toBeVisible();
    await expect(
      page.getByRole("list", { name: "Остатки и резервы по номенклатуре" }),
    ).toBeVisible();
    await settledScreenshot(page, "stock-balances");
    await expectNoViolations(page, "остатки на телефоне");

    await spaGoto(page, "/erp/stock?view=orders");
    await expect(page.getByRole("list", { name: "Заказы партнёрам" })).toBeVisible();
    await settledScreenshot(page, "stock-orders");
    await expectNoViolations(page, "заказы на телефоне");

    await spaGoto(page, `/erp/stock/${encodeURIComponent(OVERDUE)}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${OVERDUE}` }),
    ).toBeVisible();
    // на телефоне «Сведения» и «История» — в боковом окне: открывается кнопкой в шапке
    await page.getByTestId("panel-toggle").click();
    await expect(page.getByRole("tab", { name: "История" })).toBeVisible();
    await expect(page.getByRole("tab", { name: "Сведения" })).toBeVisible();
    await settledScreenshot(page, "order-overdue");
    await expectNoViolations(page, "карточка заказа на телефоне");

    await spaGoto(page, "/erp/stock/new");
    await expect(
      page.getByRole("heading", { level: 1, name: "Новый заказ партнёру" }),
    ).toBeVisible();
    await page.getByRole("button", { name: /^Строки/, expanded: false }).click();
    await expect(page.getByLabel("Комментарий партнёру")).toBeVisible();
    await settledScreenshot(page, "order-create-notes");
    await expectNoViolations(page, "новый заказ на телефоне");

    await spaGoto(page, "/erp/stock?view=receipts");
    await expect(
      page.getByRole("list", { name: "Строки подтверждённых заказов, ждущие товара" }),
    ).toBeVisible();
    await settledScreenshot(page, "stock-receipts");
    await expectNoViolations(page, "приёмка на телефоне");

    await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
    ).toBeVisible();
    await settledScreenshot(page, "calc-stock");
    await expectNoViolations(page, "расчёт со складом на телефоне");
  });
});
