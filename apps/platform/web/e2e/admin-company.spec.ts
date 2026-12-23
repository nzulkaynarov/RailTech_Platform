import { appendFileSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { type Locator, type Page, expect, test } from "@playwright/test";

import {
  loginAndWait,
  openAvatarMenu,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
} from "./support/app";
import { chooseOption, pickFiles } from "./support/fields";
import { pickRowAction } from "./support/rowActions";

// Компания на MSW (W13-A3; SET-IA — бывшие вкладки «Компании и бланков» стали страницами групп «Компания» и «Процессы», старый
// адрес `?tab=` уводит на новую): каждое действие экрана, права, axe на 1440, 1280 и 390, снимки (`E2E_SCREENSHOT_DIR`).
const WIDTHS = [1440, 1280, 390] as const;

/** Минимальный настоящий PNG 1×1: файл уходит как `multipart/form-data` через service worker MSW. */
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAHtPlwQAAAABJRU5ErkJggg==",
  "base64",
);

/** Бывшая вкладка → заголовок страницы, куда она переехала, и заголовок части на ней. */
const TABS = [
  ["details", "Реквизиты и бланк", "Реквизиты компании"],
  ["brand", "Реквизиты и бланк", "Бланк и бренд документов"],
  ["numbering", "Нумерация", "Нумерация документов"],
  ["quote", "Продажи", "Условия нового КП"],
  ["charges", "Справочники", "Статьи расхода КП"],
  ["templates", "Шаблоны", "Шаблоны документов"],
  ["reference", "Справочники", "Страны"],
  ["categories", "Справочники", "Категории каталога и запросы на них"],
  ["platform", "Налоги и валюты", "Курсы валют"],
] as const;

async function expectNoViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  // Образцы документов — изолированные рамки (`sandbox=""`): скрипты в них не выполняются, axe не может опросить рамку и
  // ждёт её до таймаута. Содержимое образца — документ ERP, а не интерфейс Платформы; сама рамка (имя, размер) проверяется.
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .exclude("iframe.pf-co-frame")
    .analyze();
  // Итог axe рядом со снимками (`axe-results.txt`), как в других задачах.
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (dir) {
    appendFileSync(
      `${dir}/axe-results.txt`,
      `${context}: axe violations=${String(results.violations.length)}\n`,
    );
  }
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

async function openCompany(page: Page, tab: string): Promise<void> {
  await spaGoto(page, `/admin/company?tab=${tab}`);
  const [, h1, h2] = TABS.find(([key]) => key === tab) ?? ["", "Реквизиты и бланк", ""];
  await expect(page.getByRole("heading", { level: 1, name: h1, exact: true })).toBeVisible();
  if (tab !== "templates") {
    await expect(page.getByRole("heading", { level: 2, name: h2 })).toBeAttached();
  }
}

async function signOut(page: Page): Promise<void> {
  await openAvatarMenu(page);
  await page.getByRole("menuitem", { name: "Выйти" }).click();
  await expect(page).toHaveURL(/\/login/);
}

/**
 * Выбор в antd Select с поиском: фокус, ввод части названия, Enter. Нажатием мыши список не открываем: поле ввода лежит под
 * подписью выбранного значения, а пункты списка появляются с анимацией antd (под нагрузкой «нажать» ждёт их долго).
 */
async function choose(page: Page, select: Locator, text: string): Promise<void> {
  await select.focus();
  await page.keyboard.type(text);
  await page.keyboard.press("Enter");
  await expect(
    select.locator("xpath=ancestor::div[contains(@class,'ant-select')][1]"),
  ).toContainText(text);
}

/** Справочник — выпадающий список над содержимым «Справочников» при любой ширине (НАСТ-1: второго меню слева нет). */
async function pickList(page: Page, name: string): Promise<void> {
  await chooseOption(page.getByLabel("Справочники по разделам"), name);
}

const toast = (page: Page, text: string) => page.locator(".ant-message").getByText(text);

test.describe("Компания: права и меню", () => {
  test.skip(({ isMobile }) => isMobile, "сценарий на десктопе; ширины проверяет блок axe");

  test("менеджер: пункта «Компания» в меню нет, по адресу — «Нет доступа»", async ({ page }) => {
    await loginAndWait(page, "manager@demo.example");
    await expect(page.getByRole("link", { name: "Реквизиты и бланк" })).toHaveCount(0);
    await spaGoto(page, "/admin/company");
    await expect(page.getByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
  });

  test("директор и администратор видят пункт «Реквизиты и бланк» в группе «Компания» и открывают страницу", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, "/admin");
    await page
      .getByRole("navigation", { name: "Разделы модуля" })
      .getByRole("link", { name: "Реквизиты и бланк", exact: true })
      .click();
    await expect(page).toHaveURL(/\/admin\/company/);
    await expect(page.getByRole("heading", { level: 1, name: "Реквизиты и бланк" })).toBeVisible();
    // одна страница с частями вместо девяти вкладок
    await expect(page.getByRole("tab")).toHaveCount(0);
    await signOut(page);

    await loginAndWait(page, "admin@demo.example");
    await openCompany(page, "details");
  });
});

test.describe("Компания: реквизиты, бланк, нумерация, условия КП", () => {
  test.skip(({ isMobile }) => isMobile, "сценарий на десктопе");

  test("реквизиты: правка телефона сохраняется и переживает перезагрузку; логотип загружается и удаляется", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "details");
    // Без правок бар сохранения невидим (UX-1b, S6)
    await expect(page.getByRole("button", { name: "Сохранить реквизиты" })).toBeHidden();

    // реквизиты — секциями (§4.1a): телефон — в «Контактах», ИНН и логотип — в «Компании»
    await page.getByRole("button", { name: /^Контакты/, expanded: false }).click();
    await page.getByLabel("Телефон", { exact: true }).fill("+998 11 111 11 11");
    await page.getByRole("button", { name: "Сохранить реквизиты" }).click();
    await expect(toast(page, "Сохранено")).toBeVisible();

    await page.getByRole("button", { name: /^Компания/, expanded: false }).click();
    await page.getByLabel(/^ИНН/).fill("12");
    await page.getByRole("button", { name: "Сохранить реквизиты" }).click();
    await expect(page.getByText("ИНН — 9 цифр")).toBeVisible();
    await page.getByLabel(/^ИНН/).fill("123456789");

    // Тосты не накладываются на снимок: ждём, пока уйдёт «Сохранено», и только потом загружаем файл.
    await expect(page.locator(".ant-message-notice")).toHaveCount(0);
    await pickFiles(page.getByLabel("Выбрать файл: Логотип компании"), {
      name: "logo.png",
      mimeType: "image/png",
      buffer: PNG,
    });
    await expect(toast(page, "Логотип загружен")).toBeVisible();
    await expect(page.getByRole("img", { name: "Логотип" })).toBeVisible();
    await expect(page.locator(".ant-message-notice")).toHaveCount(1);
    await settledScreenshot(page, "company-details-logo");

    await page.reload();
    await expect(page.getByRole("heading", { level: 1, name: "Реквизиты и бланк" })).toBeVisible();
    await page.getByRole("button", { name: /^Контакты/, expanded: false }).click();
    await expect(page.getByLabel("Телефон", { exact: true })).toHaveValue("+998 11 111 11 11");
    await page.getByRole("button", { name: /^Компания/, expanded: false }).click();
    await page.getByRole("button", { name: "Удалить логотип" }).click();
    const confirm = page.getByRole("dialog", { name: "Удалить логотип компании?" });
    await confirm.getByRole("button", { name: "Удалить логотип" }).click();
    await expect(toast(page, "Логотип удалён")).toBeVisible();
    await expect(page.locator("#pf-co-part-details").getByText("Нет логотипа")).toBeVisible();
  });

  test("бланк и бренд: образец меняется до сохранения, вид документа переключается, цвет проверяется", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "brand");
    // Одни реквизиты (решение 2026-11-11): в «Бланке» они только показаны, правятся в карточке компании.
    await expect(page.getByText("Реквизиты в документах — из карточки компании")).toBeVisible();
    await expect(page.getByRole("link", { name: "Изменить реквизиты" })).toHaveAttribute(
      "href",
      "/admin/company?part=details",
    );
    await expect(page.getByLabel("Банковские реквизиты", { exact: true })).toHaveCount(0);
    // Образец — PDF настоящего генератора в общем просмотрщике (ДОК-14): страницы — картинки с названием образца
    await expect(page.getByRole("img", { name: /Образец: КП/ }).first()).toBeVisible();

    await page.getByLabel("Основной цвет", { exact: true }).fill("#047857");
    await page.locator(".ant-segmented-item-label", { hasText: "Договор" }).click();
    await expect(page.getByRole("img", { name: /Образец: Договор/ }).first()).toBeVisible();
    await settledScreenshot(page, "company-brand-edited");

    await page.getByLabel("Основной цвет", { exact: true }).fill("red");
    await page.getByRole("button", { name: "Сохранить бланк" }).click();
    await expect(page.getByText("Цвет в формате #RRGGBB")).toBeVisible();
    await page.getByLabel("Основной цвет", { exact: true }).fill("#047857");
    await page.getByLabel("Подписант", { exact: true }).fill("Демо Подписантов");
    await page.getByRole("button", { name: "Сохранить бланк" }).click();
    await expect(toast(page, "Сохранено")).toBeVisible();

    await pickFiles(page.getByLabel("Выбрать файл: Логотип бланка"), {
      name: "brand.png",
      mimeType: "image/png",
      buffer: PNG,
    });
    await expect(toast(page, "Логотип загружен")).toBeVisible();
  });

  test("нумерация: образец номеров по черновику, ошибка маски и занятого префикса, сохранение", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "numbering");
    const samples = page.getByRole("list", { name: "Образец номеров" });
    await expect(samples.getByText(/DEMO-QT-\d{4}\/001/)).toBeVisible();

    await page.getByLabel("Префикс нумерации").fill("ACME");
    await expect(samples.getByText(/ACME-QT-\d{4}\/001/)).toBeVisible();
    await page.getByLabel("Ширина счётчика").fill("6");
    await expect(samples.getByText(/ACME-QT-\d{4}\/000001/)).toBeVisible();
    await expect(
      page.getByText("Новые номера пойдут по этой схеме; выданные не меняются."),
    ).toBeVisible();

    await page.getByLabel("Маска номера").fill("{type}-");
    await expect(page.getByText("В маске обязательна часть {seq}")).toBeVisible();
    await expect(page.getByRole("button", { name: "Сохранить нумерацию" })).toBeDisabled();
    await page.getByLabel("Маска номера").fill("{prefix}{type}-{YYYY}-{seq}");

    await page.getByLabel("Префикс нумерации").fill("TAKEN");
    await page.getByRole("button", { name: "Сохранить нумерацию" }).click();
    await expect(page.getByText("Префикс занят другой компанией")).toBeVisible();
    await settledScreenshot(page, "company-numbering-error");

    await page.getByLabel("Префикс нумерации").fill("ACME");
    await page.getByRole("button", { name: "Сохранить нумерацию" }).click();
    await expect(toast(page, "Нумерация сохранена")).toBeVisible();
  });

  test("условия КП: директор меняет маржу, администратор маржи не видит", async ({ page }) => {
    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "quote");
    await page.getByLabel("Минимальная маржа, %").fill("6");
    await page.getByLabel("Срок действия КП, дней").fill("30");
    await page.getByRole("button", { name: "Сохранить условия" }).click();
    await expect(toast(page, "Сохранено")).toBeVisible();
    await signOut(page);

    await loginAndWait(page, "admin@demo.example");
    await openCompany(page, "quote");
    await expect(page.getByLabel("Срок действия КП, дней")).toHaveValue("30");
    await expect(page.getByLabel("Минимальная маржа, %")).toHaveCount(0);
    await expect(page.getByText(/Поля маржи скрыты/)).toBeVisible();
  });
});

test.describe("Компания: статьи расхода, шаблоны, справочники", () => {
  test.skip(({ isMobile }) => isMobile, "сценарий на десктопе");

  test("статьи расхода: добавить, изменить, удалить с «Что произойдёт»", async ({ page }) => {
    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "charges");
    await page.getByRole("button", { name: "Добавить статью" }).click();
    const dialog = page.getByRole("region", { name: "Новая статья расхода" });
    await choose(page, dialog.getByLabel("Базис поставки"), "DAP");
    await choose(page, dialog.getByLabel("Статья", { exact: true }), "Доставка до склада");
    await dialog.getByLabel("Сумма").fill("250");
    await settledScreenshot(page, "company-charges-add");
    await dialog.getByRole("button", { name: "Сохранить" }).click();
    await expect(toast(page, "Сохранено")).toBeVisible();
    await expect(page.getByRole("row", { name: /Доставка до склада/ })).toContainText("250");

    await pickRowAction(page, "Доставка до склада · DAP", "Изменить");
    const edit = page.getByRole("region", { name: "Изменить статью расхода" });
    await edit.getByLabel("Сумма").fill("300");
    await edit.getByRole("button", { name: "Сохранить" }).click();
    await expect(page.getByRole("row", { name: /Доставка до склада/ })).toContainText("300");

    await pickRowAction(page, "Доставка до склада · DAP", "Удалить");
    const confirm = page.getByRole("dialog", { name: /Удалить статью/ });
    await confirm.getByRole("button", { name: "Удалить" }).click();
    await expect(page.getByRole("row", { name: /Доставка до склада/ })).toHaveCount(0);
  });

  test("шаблоны документов: копия образца, правка с образцом, нельзя удалить используемый", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "templates");
    await pickRowAction(page, "Образец: договор поставки", "Скопировать к себе");
    const copy = page.getByRole("dialog", { name: /Скопировать/ });
    await copy.getByLabel("Название").fill("Договор поставки (профили)");
    await copy.getByRole("button", { name: "Скопировать к себе" }).click();
    await expect(toast(page, "Копия создана")).toBeVisible();

    await pickRowAction(page, "Договор поставки (профили)", "Изменить");
    const editor = page.getByRole("region", { name: "Изменить шаблон документа" });
    // ШАБЛ-1: разметка спрятана, правка текста руками — по «Показать разметку»
    await editor.getByRole("button", { name: "Показать разметку" }).click();
    const body = editor.getByLabel(/^Текст шаблона/);
    await body.fill(
      "<p>{{buyer_name}} {{mystery}}</p>{{doc.spec_table}}{{doc.totals}}{{doc.requisites_and_signatures}}",
    );
    await expect(editor.getByText("Неизвестное поле {{mystery}}")).toBeVisible();
    await expect(
      editor.getByRole("img", { name: /Образец документа по шаблону/ }).first(),
    ).toBeVisible();
    await settledScreenshot(page, "company-templates-editor");
    await editor.getByRole("button", { name: "Сохранить" }).click();
    await expect(toast(page, "Сохранено")).toBeVisible();

    await pickRowAction(page, "Договор поставки (наш)", "Удалить");
    const confirm = page.getByRole("dialog", { name: /Удалить шаблон/ });
    await confirm.getByRole("button", { name: "Удалить" }).click();
    await expect(
      confirm.getByText("По шаблону уже оформлены документы. Отключите его вместо удаления."),
    ).toBeVisible();
    await confirm.getByRole("button", { name: "Отмена" }).click();

    await pickRowAction(page, "Договор поставки (профили)", "Удалить");
    await page
      .getByRole("dialog", { name: /Удалить шаблон/ })
      .getByRole("button", { name: "Удалить" })
      .click();
    await expect(toast(page, "Шаблон удалён")).toBeVisible();
  });

  test("шаблоны писем: включить шаблон, показать образец, создать новый", async ({ page }) => {
    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "templates");
    await page.getByRole("tab", { name: "Письма" }).click();
    await pickRowAction(page, "quote_sent", "Изменить");
    const editor = page.getByRole("region", { name: "Изменить шаблон письма" });
    await editor.getByLabel("Шаблон действует").check();
    await expect(editor.getByText(/сразу заменит файловый/)).toBeVisible();
    await editor.getByRole("button", { name: "Показать образец" }).click();
    await expect(
      editor.frameLocator('iframe[title="Образец письма"]').getByText("Направляем КП"),
    ).toBeVisible();
    await settledScreenshot(page, "company-email-editor");
    await editor.getByRole("button", { name: "Сохранить" }).click();
    await expect(toast(page, "Сохранено")).toBeVisible();

    await page.getByRole("button", { name: "Создать шаблон письма" }).click();
    const create = page.getByRole("region", { name: "Новый шаблон письма" });
    await create.getByLabel("Ключ письма").fill("act_issued");
    await create.getByLabel("Тема").fill("Акт {{number}}");
    await create.getByLabel("Текст письма", { exact: true }).fill("Акт выпущен.");
    await create.getByRole("button", { name: "Сохранить" }).click();
    await expect(page.getByRole("row", { name: /act_issued/ })).toBeVisible();

    await pickRowAction(page, "act_issued", "Удалить");
    await page
      .getByRole("dialog", { name: /Удалить шаблон/ })
      .getByRole("button", { name: "Удалить" })
      .click();
    await expect(page.getByRole("row", { name: /act_issued/ })).toHaveCount(0);
  });

  test("справочники: добавить страну, скрыть валюту, используемую строку не удалить", async ({
    page,
  }) => {
    // Директор с «Настройками компании» правит справочники «Расчёта», как и раньше (общий ресурс, 2026-11-11).
    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "reference");
    await page.getByRole("button", { name: "Добавить значение" }).click();
    const dialog = page.getByRole("region", { name: "Новое значение" });
    await dialog.getByLabel("Код", { exact: true }).fill("TR");
    await dialog.getByLabel("Название по-русски").fill("Турция");
    await dialog.getByRole("button", { name: "Сохранить" }).click();
    await expect(page.getByRole("row", { name: /Турция/ })).toBeVisible();

    await pickRowAction(page, "Узбекистан", "Удалить");
    const confirm = page.getByRole("dialog", { name: /Удалить/ });
    await confirm.getByRole("button", { name: "Удалить" }).click();
    await expect(confirm.getByText(/можно только скрыть/)).toBeVisible();
    await confirm.getByRole("button", { name: "Отмена" }).click();

    await pickList(page, "Валюты");
    await pickRowAction(page, "Евро", "Скрыть");
    await expect(page.getByRole("row", { name: /Евро/ })).toContainText("Скрыто");
    await pickRowAction(page, "Евро", "Вернуть");
    await expect(page.getByRole("row", { name: /Евро/ })).toContainText("Действует");
    // Валюты ведёт ЦБ (2026-11-11): источник и дата видны, «Обновить» — только у администратора.
    await expect(page.getByText(/^Источник: ЦБ · /)).toBeVisible();
    await expect(page.getByRole("row", { name: /Евро/ })).toContainText("ЦБ · ");
    await expect(page.getByRole("button", { name: "Обновить" })).toHaveCount(0);
    await settledScreenshot(page, "company-reference-currencies");
  });

  test("валюты из ЦБ: администратор обновляет список, ручная валюта помечена «Вручную»", async ({
    page,
  }) => {
    await loginAndWait(page, "admin@demo.example");
    await page.goto("/admin/dictionaries?list=currencies");
    await expect(page.getByText(/^Источник: ЦБ · /)).toBeVisible();
    await expect(page.getByRole("row", { name: /UZS/ })).toContainText("Вручную");
    await page.getByRole("button", { name: "Обновить" }).click();
    await expect(page.getByText(/Обновление запущено/)).toBeVisible();
    await settledScreenshot(page, "currencies-cbu-refresh");
  });
});

test.describe("Компания: категории, запросы, платформенные настройки", () => {
  test.skip(({ isMobile }) => isMobile, "сценарий на десктопе");

  test("категории: добавить подкатегорию, переименовать, удалить; с подкатегориями — отказ словами", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "categories");
    await page
      .getByRole("button", { name: "Подкатегория: добавить в «Электрооборудование»" })
      .click();
    const dialog = page.getByRole("region", { name: "Новая категория" });
    await dialog.getByLabel("Название").fill("Кабели");
    await dialog.getByRole("button", { name: "Сохранить" }).click();
    await expect(page.getByText("Кабели", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Изменить: Кабели" }).click();
    const edit = page.getByRole("region", { name: "Изменить категорию" });
    await edit.getByLabel("Название").fill("Силовые кабели");
    await edit.getByRole("button", { name: "Сохранить" }).click();
    await expect(page.getByText("Силовые кабели", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Удалить: Подвижной состав" }).click();
    const blocked = page.getByRole("dialog", { name: /Удалить категорию/ });
    await blocked.getByRole("button", { name: "Удалить" }).click();
    await expect(
      blocked.getByText("У категории есть подкатегории. Сначала перенесите или удалите их."),
    ).toBeVisible();
    await blocked.getByRole("button", { name: "Отмена" }).click();

    await page.getByRole("button", { name: "Удалить: Силовые кабели" }).click();
    await page
      .getByRole("dialog", { name: /Удалить категорию/ })
      .getByRole("button", { name: "Удалить" })
      .click();
    await expect(page.getByText("Силовые кабели", { exact: true })).toHaveCount(0);
  });

  test("запросы на категории: администратор отклоняет с причиной и одобряет с выбором категории", async ({
    page,
  }) => {
    await loginAndWait(page, "admin@demo.example");
    await openCompany(page, "categories");
    await page.locator(".ant-segmented-item-label", { hasText: "Запросы (2)" }).click();
    await expect(page.getByRole("row", { name: /Кабели силовые/ })).toContainText(
      "На рассмотрении",
    );
    await settledScreenshot(page, "company-category-requests");

    await page.getByRole("button", { name: "Отклонить запрос: Кабели силовые" }).click();
    const reject = page.getByRole("dialog", { name: /Отклонить запрос/ });
    await expect(reject.getByText("Причина обязательна")).toBeVisible();
    await reject.getByLabel("Причина отказа").fill("Дубль существующей категории");
    await settledScreenshot(page, "company-category-reject");
    await reject.getByRole("button", { name: "Отклонить" }).click();
    await expect(toast(page, "Запрос отклонён")).toBeVisible();
    await expect(page.getByRole("row", { name: /Кабели силовые/ })).toContainText("Отклонён");
    await expect(page.getByRole("row", { name: /Кабели силовые/ })).toContainText(
      "Дубль существующей категории",
    );

    await page.getByRole("button", { name: "Одобрить запрос: Насосные агрегаты" }).click();
    const approve = page.getByRole("dialog", { name: /Одобрить запрос/ });
    await choose(page, approve.getByLabel("Категория, которую вы завели для запроса"), "Крепёж");
    await approve.getByRole("button", { name: "Одобрить" }).click();
    await expect(toast(page, "Запрос одобрен")).toBeVisible();
    await expect(page.getByRole("row", { name: /Насосные агрегаты/ })).toContainText("Одобрен");
  });

  test("запросы: директору ERP решение не доверяет — отказ словами, запрос остаётся", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "categories");
    await page.locator(".ant-segmented-item-label", { hasText: "Запросы (2)" }).click();
    await page.getByRole("button", { name: "Одобрить запрос: Кабели силовые" }).click();
    const approve = page.getByRole("dialog", { name: /Одобрить запрос/ });
    await choose(page, approve.getByLabel("Категория, которую вы завели для запроса"), "Крепёж");
    await approve.getByRole("button", { name: "Одобрить" }).click();
  });

  test("платформенные настройки: администратор меняет адрес поддержки; директору ERP откажет", async ({
    page,
  }) => {
    await loginAndWait(page, "admin@demo.example");
    await openCompany(page, "platform");
    await expect(page.getByText(/1 USD = 12\s650,50 сум/)).toBeVisible();
    // второго поля НДС нет: расчёт читает только «Ставку НДС в новом КП»; форма шлёт один адрес поддержки
    await expect(page.getByLabel("Ставка НДС, %")).toHaveCount(0);
    // Адрес поддержки — на «Реквизитах и бланке» (ЕВ-2а)
    await openCompany(page, "details");
    await page.getByLabel("Адрес поддержки").fill("help@rt.uz");
    await page.getByRole("button", { name: "Сохранить настройки" }).click();
    await expect(toast(page, "Сохранено")).toBeVisible();
    await signOut(page);

    await loginAndWait(page, "director@demo.example");
    await openCompany(page, "details");
    await page.getByLabel("Адрес поддержки").fill("other@rt.uz");
    await page.getByRole("button", { name: "Сохранить настройки" }).click();
  });
});

// на телефоне списки настроек — карточками, а не строками таблицы (UI-LAYOUT-4)
const rowOf = (scope: Page | Locator, width: number, text: RegExp) =>
  scope.getByRole(width < 600 ? "listitem" : "row").filter({ hasText: text });

test.describe("Курс USD → UZS: ручной ввод (W13C-F6)", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 390] as const) {
    test(`ввод курса, ошибка у поля, журнал на ${String(width)}: axe без нарушений, снимки`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "admin@demo.example");
      await openCompany(page, "platform");
      const section = page.getByRole("region", { name: "Курс валюты к суму" });
      const journal = section.getByRole(width < 600 ? "list" : "region", { name: "Журнал курса" });
      await expect(section.getByText(/1 USD = 12\s650,50 сум/)).toBeVisible();
      await expect(section.getByText("Автозагрузка (ЦБ РУз)")).toBeVisible();
      await expect(journal).toBeVisible();
      await expectNoViolations(page, `fx default ${String(width)}`);
      await settledScreenshot(page, "fx-rate-default");

      // ошибка у поля: ноль не курс, на сервер не уходит
      await section.getByLabel("Курс, сум за 1 USD").fill("0");
      await section.getByRole("button", { name: "Сохранить курс" }).click();
      await expect(section.getByText(/Курс — число больше нуля/)).toBeVisible();
      await expectNoViolations(page, `fx error ${String(width)}`);
      await settledScreenshot(page, "fx-rate-error");

      // ввод запятой: курс, источник и журнал обновились
      await section.getByLabel("Курс, сум за 1 USD").fill("12700,5");
      await section.getByRole("button", { name: "Сохранить курс" }).click();
      await expect(toast(page, "Курс сохранён")).toBeVisible();
      await expect(section.getByText(/1 USD = 12\s700,50 сум/)).toBeVisible();
      await expect(
        section.locator(".ant-tag", { hasText: "Введён вручную" }).first(),
      ).toBeVisible();
      await expect(rowOf(section, width, /12\s700,50/).getByText("Ввод вручную")).toBeVisible();
      await expectNoViolations(page, `fx saved ${String(width)}`);
      await settledScreenshot(page, "fx-rate-saved");
      await journal.scrollIntoViewIfNeeded();
      await settledScreenshot(page, "fx-rate-journal");
    });
  }
});

test.describe("Компания: axe и снимки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`все вкладки на ${String(width)}: axe без нарушений, снимки`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      for (const [tab] of TABS) {
        await openCompany(page, tab);
        // данные вкладки пришли: форма, список или таблица, а не скелетон
        await expect(page.locator(".ant-skeleton, [data-pf-skeleton]")).toHaveCount(0);
        await expect(page.locator(".pf-co-body").first()).toBeVisible();
        if (tab === "brand") {
          await expect(page.getByRole("img", { name: /Образец/ }).first()).toBeVisible();
        }
        if (tab === "numbering") {
          await expect(
            page.getByRole("list", { name: "Образец номеров" }).getByText(/\/001/).first(),
          ).toBeVisible();
          // ИМП-1: строка вида «Импорт» с обозначением IMP и годом в номере
          await expect(
            page.getByRole("list", { name: "Образец номеров" }).getByText(/IMP-\d{4}-0001/),
          ).toBeVisible();
          await page.getByLabel("Импорт", { exact: true }).scrollIntoViewIfNeeded();
          await settledScreenshot(page, `imp1a-numbering-import`);
        }
        await expectNoViolations(page, `${tab} ${String(width)}`);
        await settledScreenshot(page, `company-${tab}`);
      }
    });

    test(`условия КП: переключатель напоминаний о просрочке на ${String(width)}: axe, снимок`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/admin/notifications");
      await expect(
        page.getByRole("heading", { level: 1, name: "Уведомления", exact: true }),
      ).toBeVisible();
      const toggle = page.getByRole("switch", {
        name: "Напоминать клиентам о просроченных счетах",
      });
      await toggle.scrollIntoViewIfNeeded();
      await expect(toggle).not.toBeChecked();
      await toggle.click();
      await expect(toggle).toBeChecked();
      await expectNoViolations(page, `quote remind toggle ${String(width)}`);
      await settledScreenshot(page, "company-quote-remind-toggle");
    });

    test(`окна и вторые разделы на ${String(width)}: axe без нарушений, снимки`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "admin@demo.example");

      await openCompany(page, "templates");
      await pickRowAction(page, "Акт приёмки", "Изменить");
      const editor = page.getByRole("region", { name: "Изменить шаблон документа" });
      await expect(editor.getByRole("img", { name: /Образец документа/ }).first()).toBeVisible();
      await expectNoViolations(page, `document editor ${String(width)}`);
      await settledScreenshot(page, "company-templates-editor-modal");
      await editor.getByRole("button", { name: "Отмена" }).click();

      await page.getByRole("tab", { name: "Письма" }).click();
      await expect(rowOf(page, width, /invoice_issued/)).toBeVisible();
      await expectNoViolations(page, `email templates ${String(width)}`);
      await settledScreenshot(page, "company-templates-emails");

      await openCompany(page, "reference");
      await pickList(page, "Базисы поставки");
      await expect(rowOf(page, width, /DAP/)).toBeVisible();
      await expectNoViolations(page, `reference ${String(width)}`);
      await settledScreenshot(page, "company-reference-basis");

      await openCompany(page, "categories");
      await page.locator(".ant-segmented-item-label", { hasText: "Запросы (2)" }).click();
      await expect(rowOf(page, width, /Кабели силовые/)).toBeVisible();
      await expectNoViolations(page, `requests ${String(width)}`);
      await settledScreenshot(page, "company-category-requests-list");
      await page.getByRole("button", { name: "Отклонить запрос: Кабели силовые" }).click();
      await expect(page.getByRole("dialog", { name: /Отклонить запрос/ })).toBeVisible();
      await expectNoViolations(page, `reject modal ${String(width)}`);
      await settledScreenshot(page, "company-category-reject-modal");
    });
  }
});

test.describe("Страна на языке интерфейса (план справочников, PR 6)", () => {
  for (const width of [1440, 390] as const) {
    test(`${String(width)}: на узбекском страна регистрации — «Özbekiston»`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "admin@demo.example");
      await openCompany(page, "details");
      await expect(page.getByText("Узбекистан", { exact: true })).toBeVisible();
      await openAvatarMenu(page);
      await page.getByRole("menuitem", { name: "Özbekça" }).click();
      await expect(page.locator("html")).toHaveAttribute("lang", "uz");
      await expect(page.getByText("Özbekiston", { exact: true })).toBeVisible();
      await expectNoViolations(page, `country uz ${String(width)}`);
      await settledScreenshot(page, "company-country-uz");
    });
  }
});
