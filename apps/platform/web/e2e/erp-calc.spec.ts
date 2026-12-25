import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import {
  loginAndWait,
  openAvatarMenu,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
} from "./support/app";

// Расчёт по заявке на MSW (D2-1, SPEC-v3 §7.4): сценарий ролей целиком — снабженец подтверждает товарные строки,
// гл. инженер — услугу; после второй визы «Расчёт готов» активна и отправляет черновик КП директору; роль без
// себестоимости (гл. инженер) не видит закупку и наценку; axe (WCAG 2.1 AA); на 390 px строки — карточками, «Задание» —
// лист на весь экран (@mobile, B-020).
const NUMBER = "ЗВ-2026-097";
const PANEL = "#pf-context-panel";
const READY = "Расчёт готов";
const RAIL = "Насос центробежный Н65 марки 1/11";
const DRIVE = "Привод задвижки электромеханический ЭП-6М";
const MOUNTING = "Монтаж и пусконаладка насосного агрегата";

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

async function signOut(page: Page): Promise<void> {
  await openAvatarMenu(page);
  await page.getByRole("menuitem", { name: "Выйти" }).click();
  await expect(page).toHaveURL(/\/login/);
}

async function openCalc(page: Page): Promise<void> {
  await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
  await expect(
    page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
  ).toBeVisible();
}

function line(page: Page, name: string) {
  return page.getByRole("row").filter({ has: page.getByText(name, { exact: true }) });
}

test.describe("Расчёт по заявке: снабженец и гл. инженер", () => {
  test.skip(({ isMobile }) => isMobile, "сценарий на десктопе; телефон — блок @mobile");

  test("визы по зонам → «Расчёт готов» → черновик КП директору", async ({ page }) => {
    await loginAndWait(page, "supply@demo.example");

    // Заявки в расчёте: ЗВ · клиент · стадия · срок · три индикатора виз · ответственный · «Открыть расчёт».
    await spaGoto(page, "/erp/requests");
    await expect(page.getByRole("heading", { level: 1, name: "Заявки" })).toBeVisible();
    const row = page
      .getByRole("row")
      .filter({ has: page.getByRole("link", { name: `Открыть расчёт по заявке ${NUMBER}` }) });
    await expect(row.getByText("АО «Пример Логистик»")).toBeVisible();
    await expect(row.getByText("Снабжение · ждёт")).toBeVisible();
    await expect(row.getByText("Услуги · ждёт")).toBeVisible();
    await settledScreenshot(page, "requests");
    await expectNoViolations(page, "заявки в расчёте");

    // Клик по строке — «Задание» в боковом окне без перехода.
    await row.getByText("АО «Пример Логистик»").click();
    const panel = page.locator(PANEL);
    await expect(panel.getByText(/Посчитать насосы со склада и под заказ/)).toBeVisible();
    await expect(panel.getByRole("heading", { name: "Визы по заявке" })).toBeVisible();
    await settledScreenshot(page, "requests-task");

    // Расчёт снабженца: закупка и маржа видны, «Расчёт готов» неактивна с подписью почему.
    await panel.getByRole("link", { name: "Открыть расчёт" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
    ).toBeVisible();
    await expect(
      page.getByRole("list", { name: `Путь заявки ${NUMBER}` }).locator('[aria-current="step"]'),
    ).toContainText("Расчёт");
    await expect(line(page, RAIL).getByText("Товар под заказ")).toBeVisible();
    await expect(line(page, DRIVE).getByText("На складе · 6")).toBeVisible();
    await expect(page.getByRole("button", { name: READY })).toBeDisabled();
    await expect(
      page.getByText(/без визы 3\. Ждут визы: Склад, Снабжение, Услуги\./),
    ).toBeVisible();
    await expect(line(page, MOUNTING).getByText("Услуги · ждёт")).toBeVisible();
    await settledScreenshot(page, "calc-supply");
    await expectNoViolations(page, "расчёт снабженца");

    // Правка снимает визу: цена клиенту → маржа пересчитана; затем снабженец подтверждает обе товарные строки.
    const client = line(page, RAIL).getByLabel(`Цена клиенту без НДС за единицу для «${RAIL}»`);
    await client.fill("108000000");
    await client.press("Enter");
    // 108 000 000 при закупке 90 000 000: маржа на цену 16,7 %, цена введена вручную
    await expect(line(page, RAIL).getByLabel(`Маржа, %: ${RAIL}`)).toHaveValue(/^16[.,]7$/);
    await expect(line(page, RAIL).getByTestId("price-manual")).toBeVisible();
    await line(page, RAIL)
      .getByRole("button", { name: `Подтвердить строку «${RAIL}»` })
      .click();
    await expect(line(page, RAIL).getByText("Снабжение ✓ Демо Снабженцев")).toBeVisible();
    await line(page, DRIVE)
      .getByRole("button", { name: `Подтвердить строку «${DRIVE}»` })
      .click();
    await expect(line(page, DRIVE).getByText("Склад ✓ Демо Снабженцев")).toBeVisible();
    await expect(page.getByText(/без визы 1\. Ждут визы: Услуги\./)).toBeVisible();
    await expect(page.getByRole("button", { name: READY })).toBeDisabled();
    await expect(
      line(page, MOUNTING).getByRole("button", { name: /Подтвердить строку/ }),
    ).toHaveCount(0);
    await settledScreenshot(page, "calc-supply-signed");

    // Гл. инженер: без доступа к себестоимости закупка товаров и наценка скрыты; правит ставку и дни, подтверждает услугу.
    await signOut(page);
    await loginAndWait(page, "engineer@demo.example");
    await openCalc(page);
    await expect(line(page, RAIL).getByLabel(/Закупка за единицу/)).toHaveCount(0);
    await expect(page.getByText("90 000 000")).toHaveCount(0);
    await expect(line(page, RAIL).getByText("20.0")).toHaveCount(0);
    const days = line(page, MOUNTING).getByLabel(`Дней работы бригады для «${MOUNTING}»`);
    await days.fill("4");
    await days.press("Enter");
    await expect(days).toHaveValue(/^4(\.0)?$/);
    await line(page, MOUNTING)
      .getByRole("button", { name: `Подтвердить строку «${MOUNTING}»` })
      .click();
    await expect(line(page, MOUNTING).getByText("Услуги ✓ Демо Инженеров")).toBeVisible();
    const ready = page.getByRole("button", { name: READY });
    await expect(ready).toBeEnabled();
    await settledScreenshot(page, "calc-engineer-ready");
    await expectNoViolations(page, "расчёт гл. инженера, все визы");

    // «Расчёт готов» — КП уходит директору, строки закрываются для правки.
    await ready.click();
    await expect(page.getByText(/Черновик КП КП-2026\/115 на одобрении/)).toBeVisible();
    await expect(page.getByRole("button", { name: READY })).toHaveCount(0);
    await expect(
      line(page, MOUNTING).getByLabel(`Ставка бригады для «${MOUNTING}»`),
    ).toBeDisabled();
    await settledScreenshot(page, "calc-at-director");
    await expectNoViolations(page, "расчёт у директора");
  });

  test("бухгалтер: только чтение, цены клиенту и итог — без себестоимости и цен партнёра", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openCalc(page);
    await expect(page.getByText("275 300 000")).toBeVisible();
    await expect(page.getByText("239 000 000")).toHaveCount(0);
    await expect(page.getByText(/1 500 000/)).toHaveCount(0);
    await expect(page.getByText(/Цена партнёра/)).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Подтвердить строку/ })).toHaveCount(0);
    await expect(page.getByRole("button", { name: READY })).toHaveCount(0);
    await settledScreenshot(page, "calc-accountant");
    await expectNoViolations(page, "расчёт бухгалтера");
  });

  test("условия КП: оплата, срок действия и срок поставки — в боковом окне (план 0.5)", async ({
    page,
  }) => {
    await loginAndWait(page, "supply@demo.example");
    await openCalc(page);
    const card = page.locator(".ant-card").filter({
      has: page.getByRole("heading", { level: 2, name: "Условия КП" }),
    });
    await expect(card.getByText("100% предоплата")).toBeVisible();
    await card.getByRole("button", { name: "Изменить" }).click();
    const form = page.getByRole("region", { name: "Условия КП" });
    await form.getByLabel("Условия оплаты").fill("50% предоплата, 50% по поставке");
    await form.getByLabel("Срок поставки, дней").fill("60");
    await form.getByLabel("Уточнение по сроку").fill("под заказ");
    await settledScreenshot(page, "calc-terms-form");
    await expectNoViolations(page, "условия КП, форма");
    await form.getByRole("button", { name: "Сохранить" }).click();
    await expect(form).toBeHidden();
    await expect(card.getByText("50% предоплата, 50% по поставке")).toBeVisible();
    await expect(card.getByText("60 дн. · под заказ")).toBeVisible();
    await settledScreenshot(page, "calc-terms");
    await expectNoViolations(page, "условия КП");
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(card.getByText("60 дн. · под заказ")).toBeVisible();
    const overflow = await page.evaluate<number>(
      "document.documentElement.scrollWidth - document.documentElement.clientWidth",
    );
    expect(overflow).toBeLessThanOrEqual(0);
    await settledScreenshot(page, "calc-terms");
    await expectNoViolations(page, "условия КП, 390");
  });

  test("ИИ-разбор: предложение без записи, строки добавляет человек", async ({ page }) => {
    await loginAndWait(page, "engineer@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-103")}`);
    await expect(page.getByRole("heading", { name: "Расчёт ещё не начат" })).toBeVisible();
    await settledScreenshot(page, "calc-not-started");
    await page.getByRole("button", { name: "Начать расчёт" }).click();
    await expect(
      page.getByText("Строк пока нет. Добавьте строку или разберите текст заявки."),
    ).toBeVisible();
    // WIDE-1: форма новой строки расчёта меряется на широких окнах
    await page.getByRole("button", { name: "Добавить строку" }).click();
    for (const [width, height] of [
      [1512, 900],
      [1920, 1080],
    ] as const) {
      await page.setViewportSize({ width, height });
      await expect(page.getByLabel("Единица")).toBeVisible();
      await settledScreenshot(page, "calc-add-line");
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.getByRole("button", { name: "Отмена" }).click();
    await page.getByRole("button", { name: "Разобрать заявку" }).click();
    const dialog = page.getByRole("dialog", { name: "Разбор заявки" });
    await dialog.getByRole("button", { name: "Разобрать", exact: true }).click();
    await expect(dialog.getByText("Обследование насосного агрегата · 6 шт.")).toBeVisible();
    await expect(page.getByRole("row")).toHaveCount(0);
    await settledScreenshot(page, "calc-parse");
    await expectNoViolations(page, "ИИ-разбор");
    // Гл. инженер добавляет только услугу: товарные строки снять, тип первой — «Услуга».
    await dialog.getByRole("checkbox", { name: /Крыльчатка/ }).uncheck();
    await dialog.getByRole("checkbox", { name: /Вал насоса/ }).uncheck();
    await dialog.getByRole("button", { name: "Добавить выбранные (1)" }).click();
    await expect(dialog).toBeHidden();
    await expect(line(page, "Обследование насосного агрегата").getByText("Услуга")).toBeVisible();
  });
});

test.describe("План 1.1: расчёт из окна «Создать» — файл и вставка из Excel", () => {
  test("«Создать → Расчёт»: заявка из «Моих расчётов», файл заявки, таблица из Excel без ИИ", async ({
    page,
  }) => {
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/erp/requests?mine=1&new=calc");
    await expect(
      page.getByText("Выберите заявку — откроется расчёт с разбором файла"),
    ).toBeVisible();
    await page
      .getByRole("link", { name: /ЗВ-2026-097/ })
      .first()
      .click();
    const dialog = page.getByRole("dialog", { name: "Разбор заявки" });
    await expect(dialog.getByRole("button", { name: "Загрузить файл заявки" })).toBeVisible();
    await dialog.locator('input[type="file"]').setInputFiles({
      name: "заявка.xlsx",
      mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      buffer: Buffer.from("PK\u0003\u0004"),
    });
    await expect(dialog.getByText("Обследование насосного агрегата · 6 шт.")).toBeVisible();
    await settledScreenshot(page, "calc-parse-file");
    await expectNoViolations(page, "разбор файла заявки");

    await dialog
      .getByLabel("Текст для разбора")
      .fill("Наименование\tКол-во\tЕд.\nБолт фундаментный М22\t400\tшт.\nКлемма КБ-65\t12\tкомпл.");
    await dialog.getByRole("button", { name: "Разобрать", exact: true }).click();
    await expect(dialog.getByText("Строки из таблицы: отметьте, что добавить")).toBeVisible();
    await expect(dialog.getByText("Клемма КБ-65 · 12 компл.")).toBeVisible();
    await settledScreenshot(page, "calc-parse-excel");

    // ADR-0027: позиция не из каталога получает карточку-черновик — строка помечена, её можно сопоставить с каталогом.
    await dialog.getByRole("button", { name: /^Добавить выбранные/ }).click();
    await expect(dialog).toBeHidden();
    const row = page.getByRole("row", { name: /Клемма КБ-65/ });
    await expect(row.getByText("Черновик", { exact: true })).toBeVisible();
    await expect(
      row.getByRole("button", { name: "Сопоставить с каталогом: «Клемма КБ-65»" }),
    ).toBeVisible();
    await row.scrollIntoViewIfNeeded();
    await settledScreenshot(page, "calc-draft-lines");
    await expectNoViolations(page, "строки-черновики в расчёте");
  });
});

test.describe("План 1.5: «Как в прошлой заявке»", () => {
  test("снабженец берёт состав прошлого расчёта клиента с сегодняшними ценами", async ({
    page,
  }) => {
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}`);
    await page.getByRole("button", { name: "Как в прошлой заявке" }).click();
    const dialog = page.getByRole("dialog", { name: "Как в прошлой заявке" });
    await expect(dialog.getByRole("radio").first()).toBeVisible();
    await dialog.getByRole("radio").first().check();
    await settledScreenshot(page, "calc-previous");
    await expectNoViolations(page, "«Как в прошлой заявке»");
    await dialog.getByRole("button", { name: "Скопировать состав" }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText(/^Строки добавлены/)).toBeVisible();
  });
});

test.describe("Расчёт на телефоне @mobile", () => {
  test.skip(({ isMobile }) => !isMobile, "только проект mobile (390 px)");

  test("@mobile заявки и строки карточками; «Задание» — лист на весь экран", async ({ page }) => {
    await loginAndWait(page, "engineer@demo.example");
    await spaGoto(page, "/erp/requests");
    await expect(page.getByRole("heading", { level: 1, name: "Заявки" })).toBeVisible();
    await expect(page.getByRole("list", { name: "Заявки" })).toBeVisible();
    await settledScreenshot(page, "requests");
    await expectNoViolations(page, "заявки на телефоне");

    await openCalc(page);
    await expect(
      page.getByRole("list", { name: `Строки расчёта по заявке ${NUMBER}` }),
    ).toBeVisible();
    await settledScreenshot(page, "calc");
    await expectNoViolations(page, "расчёт на телефоне");

    await page.getByRole("button", { name: "Задание и визы" }).click();
    const sheet = page.getByRole("dialog", { name: "Задание" });
    await expect(sheet.getByText(/Посчитать насосы со склада и под заказ/)).toBeVisible();
    await expect(sheet.getByRole("button", { name: "Закрыть" })).toBeVisible();
    await settledScreenshot(page, "calc-task");
    await expectNoViolations(page, "задание листом");
    await sheet.getByRole("button", { name: "Закрыть" }).click();
    await expect(sheet).toBeHidden();
  });
});

test.describe("Неактивная кнопка называет причину (Б-2)", () => {
  test("«Отправить запрос»: пока не выбран партнёр — причина под формой, на 1512, 1440 и 390", async ({
    page,
  }) => {
    await loginAndWait(page, "supply@demo.example");
    for (const width of [1512, 1440, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await openCalc(page);
      await page.reload();
      await expect(
        page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
      ).toBeVisible();
      await page.getByRole("button", { name: "Запросить цену у партнёра" }).click();
      await expect(page.getByText("Выберите партнёра.")).toBeVisible();
      await expect(page.getByRole("button", { name: "Отправить запрос" })).toBeDisabled();
      await settledScreenshot(page, "price-request-reason");
      await expectNoViolations(page, `запрос цены с причиной, ${String(width)}`);
    }
  });
});

test.describe("Расчёт после «Расчёт готов»: путь дальше (Б-1)", () => {
  test("у КП на одобрении в плашке — ссылка «Открыть КП», на 1512, 1440 и 390", async ({
    page,
  }) => {
    await loginAndWait(page, "universal@demo.example");
    for (const width of [1512, 1440, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-101")}`);
      const link = page.getByRole("link", { name: "Открыть КП КП-2026/112" });
      await expect(link).toBeVisible();
      await expect(link).toHaveAttribute(
        "href",
        `/eds/drafts/${encodeURIComponent("КП-2026/112")}`,
      );
      await settledScreenshot(page, "calc-quote-link");
      await expectNoViolations(page, `расчёт у директора со ссылкой на КП, ${String(width)}`);
    }
  });
});
