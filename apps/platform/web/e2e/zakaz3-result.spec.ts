import { expect, test, type Page } from "@playwright/test";

import { chooseOrAddAddressee } from "./support/fields";
import { companyYear, loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ЗАКАЗ-3, результат: черновики после принятого КП и после «Заказать недостающее» — откуда у каждой строки цена.
// Заказ «На дефицит» создаётся живым сценарием на моках; черновики принятого КП (с поставщиком и без) кладутся в
// хранилище мока — так выглядит склад после принятия КП. Снимки 1512 и 390 и axe — docs/screens/manualprice.
const YEAR = String(companyYear());
const SHORTAGE_ORDER = `ЗП-${YEAR}-030`;
const NO_SUPPLIER_ORDER = `ЗП-${YEAR}-031`;
const SUPPLIER_ORDER = `ЗП-${YEAR}-032`;
const WIDTHS = [1512, 390] as const;

async function shot(page: Page, name: string, width: number): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  // боковая панель «Сведения» сужает таблицу строк и прячет итог — на снимке строки полностью
  const hide = page.getByRole("button", { name: "Скрыть панель" });
  if (await hide.isVisible()) await hide.click();
  await page.mouse.move(700, 700);
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
  if (width > 600) return;
  // на телефоне таблица строк прокручивается вбок: второй снимок — колонки цены и суммы
  const moved = await page.evaluate(`(() => {
    let moved = false;
    for (const el of document.querySelectorAll("main *")) {
      if (el.scrollWidth > el.clientWidth + 4 && getComputedStyle(el).overflowX !== "visible") {
        el.scrollLeft = el.scrollWidth;
        moved = true;
      }
    }
    return moved;
  })()`);
  if (!moved) return;
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${dir}/${name}-scrolled-${String(width)}.png`, fullPage: true });
}

/**
 * Нейтральные товары для этого спека: расчёт заявки ЗВ-2026-097 и названия товаров склада подменяются в хранилище мока
 * (общие фикстуры других спеков не меняются). В расчёте: цена партнёра, цена руками и услуга.
 */
async function seedNeutralGoods(page: Page): Promise<void> {
  const line = (
    id: number,
    name: string,
    article: string,
    productId: number,
    quantity: number,
    purchase: number,
  ) => ({
    id,
    name,
    article,
    productId,
    kind: "goods",
    quantity,
    unit: "шт.",
    onHand: 0,
    supplier: null,
    leadDays: 10,
    purchase,
    crewRate: null,
    crewDays: null,
    client: Math.round(purchase * 1.15),
    visa: null,
  });
  const calc = {
    number: "ЗВ-2026-097",
    title: "Насосное оборудование с монтажом",
    client: "АО «Пример Логистик»",
    stage: "CALCULATION",
    letterNumber: "ВХ-097/26",
    letterSubject: "Запрос КП на оборудование и монтаж",
    resolution: "Посчитать.",
    decidedAt: "2026-10-27T05:30:00Z",
    decidedBy: "Демо Директоров",
    due: "2026-10-30",
    minMargin: "12.00",
    manager: "Демо Менеджеров",
    assignees: [
      { zone: "goods", name: "Демо Снабженцев" },
      { zone: "services", name: "Демо Инженеров" },
    ],
    requestText: "Просим посчитать насосы, кабель и монтаж.",
    requestLines: 3,
    started: true,
    state: "in_progress",
    quoteNumber: null,
    directorComment: null,
    lines: [
      {
        ...line(501, "Насос центробежный консольный, 15 кВт", "НЦК-15", 31, 2, 90_000_000),
        supplier: {
          name: "ООО «Вымышленная Сталь»",
          leadDays: 45,
          minOrderQty: 1,
          validUntil: "2099-12-31",
          offerPrice: "90000000.00",
        },
        partner: {
          offerId: 11,
          options: [
            {
              id: 11,
              supplier: "ООО «Вымышленная Сталь»",
              price: 90_000_000,
              currency: "UZS",
              priceDate: "2026-11-20",
              validUntil: "2099-12-31",
              freshness: "ok",
            },
          ],
        },
      },
      line(502, "Кабель силовой медный 3×95, барабан", "КС-95", 32, 4, 12_500_000),
      {
        ...line(503, "Монтаж и пусконаладка оборудования", "", 34, 2, 4_500_000),
        kind: "service",
        unit: "компл.",
        onHand: null,
        crewRate: 1_500_000,
        crewDays: 3,
      },
    ],
  };
  await page.evaluate(`(() => {
    window.localStorage.setItem("rt-pf-mock-calc-v1", JSON.stringify([${JSON.stringify(calc)}]));
    const key = "rt-pf-mock-stock-v1";
    const state = JSON.parse(window.localStorage.getItem(key) ?? "null");
    if (!state) return;
    const names = { 31: ["Насос центробежный консольный, 15 кВт", "НЦК-15"], 32: ["Кабель силовой медный 3×95, барабан", "КС-95"],
      41: ["Шкаф управления IP65", "ШУ-65"], 33: ["Клапан запорный DN50", "КЗ-50"] };
    for (const p of state.products) if (names[p.id]) [p.name, p.article] = names[p.id];
    window.localStorage.setItem(key, JSON.stringify(state));
  })()`);
}

/** Черновики принятого КП: смесь строк (цена партнёра, цена руками из расчёта, цена введена в заказе) и без поставщика. */
async function seedAcceptedQuoteDrafts(page: Page): Promise<void> {
  await page.evaluate(`(() => {
    const key = "rt-pf-mock-stock-v1";
    const state = JSON.parse(window.localStorage.getItem(key));
    const at = new Date().toISOString();
    const log = [{ kind: "created", at, by: "Демо Снабженцев", detail: null }];
    const base = { expectedDate: null, note: "", currency: "UZS", createdAt: at, createdBy: "Демо Снабженцев",
      sentAt: null, sentTo: null, confirmedAt: null, receivedAt: null, cancelledAt: null, cancelReason: null, status: "draft", log };
    state.orders.push({ ...base, id: 31, number: ${JSON.stringify(NO_SUPPLIER_ORDER)}, supplierId: 0,
      lines: [{ id: 310, productId: 33, name: "Клапан запорный DN50", article: "КЗ-50", unit: "шт.",
        quantity: 3, received: 0, unitPrice: "8400000.00", request: "ЗВ-2026-101", lineId: 511 }] });
    state.orders.push({ ...base, id: 32, number: ${JSON.stringify(SUPPLIER_ORDER)}, supplierId: 5,
      lines: [
        { id: 320, productId: 31, name: "Насос центробежный консольный, 15 кВт", article: "НЦК-15", unit: "шт.", quantity: 2,
          received: 0, unitPrice: "90000000.00", request: "ЗВ-2026-097", lineId: 501, offer: { incoterms: "FCA", validUntil: "2099-12-31" } },
        { id: 321, productId: 32, name: "Кабель силовой медный 3×95, барабан", article: "КС-95", unit: "шт.", quantity: 4,
          received: 0, unitPrice: "12500000.00", request: "ЗВ-2026-097", lineId: 502 },
        { id: 322, productId: 41, name: "Шкаф управления IP65", article: "ШУ-65", unit: "компл.", quantity: 10,
          received: 0, unitPrice: "185000.00", request: null, lineId: null },
      ] });
    const names = { 31: ["Насос центробежный консольный, 15 кВт", "НЦК-15"], 32: ["Кабель силовой медный 3×95, барабан", "КС-95"],
      41: ["Шкаф управления IP65", "ШУ-65"], 33: ["Клапан запорный DN50", "КЗ-50"] };
    for (const p of state.products) if (names[p.id]) [p.name, p.article] = names[p.id];
    state.orderSeq = 32;
    window.localStorage.setItem(key, JSON.stringify(state));
  })()`);
}

for (const width of WIDTHS) {
  test(`ЗАКАЗ-3: результат — черновики с источником цены (${String(width)})`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 1300 : 982 });
    await loginAndWait(page, "supply@demo.example");
    await seedNeutralGoods(page);

    // «Заказать недостающее» → «На дефицит» → «Создать черновик»: цены переходят из расчёта
    await spaGoto(page, "/erp/stock/new?mode=shortage&request=ЗВ-2026-097");
    await expect(page.getByRole("radio", { name: "На дефицит заявки" })).toBeChecked();
    await chooseOrAddAddressee(page, "ООО «Вымышленная Сталь»", "Партнёр");
    await page.getByRole("button", { name: "Создать черновик" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${SHORTAGE_ORDER}` }),
    ).toBeVisible();
    // на телефоне строки заказа — карточки, на широком экране — таблица
    const lines =
      width === 390
        ? page.getByRole("list", { name: `Состав заказа ${SHORTAGE_ORDER}` })
        : page.getByRole("table");
    await expect(lines.getByText("Насос центробежный консольный, 15 кВт")).toBeVisible();
    await expect(lines.getByText("Кабель силовой медный 3×95, барабан")).toBeVisible();
    // «Под заявку» не пропадает и на телефоне: подпись и ссылка на расчёт заявки
    if (width === 390) {
      await expect(lines.getByText("Под заявку").first()).toBeVisible();
    }
    await expect(lines.getByRole("link", { name: "ЗВ-2026-097" }).first()).toBeVisible();
    // цена есть у обеих строк (партнёр и расчёт), «Без цены» нет, монтаж (услуга) в заказ не попал
    await expect(page.getByText("90 000 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("12 500 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("из расчёта")).toHaveCount(1);
    await expect(page.getByText(/Цена партнёра: /)).toHaveCount(1);
    await expect(page.getByText(/Без цены/)).toHaveCount(0);
    await expect(page.getByText("Монтаж и пусконаладка")).toHaveCount(0);
    await expectNoViolations(page, "черновик «На дефицит», цены из расчёта");
    await shot(page, "result-shortage-draft", width);

    // как после принятия КП: черновик с поставщиком и черновик без поставщика
    await seedAcceptedQuoteDrafts(page);
    await page.reload();

    await spaGoto(page, "/erp/stock?view=orders");
    await expect(page.getByText("Поставщик не выбран").first()).toBeVisible();
    await expect(page.getByText(SUPPLIER_ORDER).first()).toBeVisible();
    await expect(page.getByText(SHORTAGE_ORDER).first()).toBeVisible();
    await expectNoViolations(page, "список: черновики поставщиков и «Поставщик не выбран»");
    await shot(page, "result-drafts-list", width);

    await spaGoto(page, `/erp/stock/${SUPPLIER_ORDER}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${SUPPLIER_ORDER}` }),
    ).toBeVisible();
    // три строки, ни одна не потеряна; у каждой — цена; источник: партнёр / «из расчёта» / введена в заказе
    await expect(page.getByText("Шкаф управления IP65").first()).toBeVisible();
    await expect(page.getByText("90 000 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("12 500 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("185 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText(/Цена партнёра: /)).toHaveCount(1);
    await expect(page.getByText("из расчёта")).toHaveCount(1);
    await expect(page.getByText(/Без цены/)).toHaveCount(0);
    // плашка называет только то, чего не хватает: дата (цены есть)
    await expect(page.getByText("Нет ожидаемой даты")).toBeVisible();
    await expect(page.getByText(/Внесите/)).toHaveCount(0);
    await expectNoViolations(page, "черновик поставщика, источники цен");
    await shot(page, "result-supplier-draft", width);

    await spaGoto(page, `/erp/stock/${NO_SUPPLIER_ORDER}`);
    await expect(page.getByText(/строки принятого КП/)).toHaveCount(0); // пояснения нет: говорят подзаголовок и кнопка
    await expect(page.getByText("Поставщик не выбран").first()).toBeVisible();
    await expect(page.getByText("Нет ожидаемой даты")).toBeVisible();
    // ORDER-DATE-1: без поставщика подсказка называет кнопку, за которой и дата
    await expect(page.getByText(/кнопка «Выбрать поставщика»/)).toBeVisible();
    await expect(page.getByText(/Внесите/)).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Выбрать поставщика" })).toBeVisible();
    await expect(page.getByText("Клапан запорный DN50").first()).toBeVisible();
    await expect(page.getByText("8 400 000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("из расчёта")).toHaveCount(1);
    await expect(page.getByRole("button", { name: "Отправить партнёру" })).toHaveCount(0);
    await expectNoViolations(page, "черновик без поставщика, действие выбора");
    await shot(page, "result-no-supplier-draft", width);
  });
}
