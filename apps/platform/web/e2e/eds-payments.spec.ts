import AxeBuilder from "@axe-core/playwright";
import { type Locator, type Page, expect, test } from "@playwright/test";

import {
  loginAndWait,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
  confirmDialog,
} from "./support/app";
import { pickFiles } from "./support/fields";

// EDS · «Счета и оплаты» бухгалтера на MSW (D2-4): сценарий целиком — платёжка клиента на подтверждение → сверка с выпиской →
// «Подтвердить оплату» → счёт «Оплачен»; частичная оплата с видимым остатком; «Запросить платёжное поручение»; записка к оплате →
// «Оплачено» (дата, сумма, платёжка); менеджер читает без кнопок; снабженцу раздел закрыт; axe (WCAG 2.1 AA) на списке,
// карточке и записках; на 390 px — карточки и лист «Оплата» на весь экран (@mobile).
const PANEL = "#pf-context-panel";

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

async function openPayments(page: Page, query = ""): Promise<void> {
  await spaGoto(page, `/eds/payments${query}`);
  await expect(page.getByRole("heading", { level: 1, name: "Финансы" })).toBeVisible();
}

/** Левый и правый край самого текста (не ячейки с её отступами). */
/** Что нужно от узла страницы: в типах e2e нет DOM. */
interface TextNode {
  ownerDocument: {
    createRange(): {
      selectNodeContents(node: unknown): void;
      getBoundingClientRect(): { left: number; right: number };
    };
  };
}

function textEdges(target: Locator): Promise<{ left: number; right: number }> {
  return target.evaluate((element) => {
    const node = element as unknown as TextNode;
    const range = node.ownerDocument.createRange();
    range.selectNodeContents(node);
    const { left, right } = range.getBoundingClientRect();
    return { left, right };
  });
}

function row(page: Page, label: string) {
  return page.getByRole("row").filter({
    has: page.getByRole("link", { name: new RegExp(`^Показать .* ${label} в боковом окне`) }),
  });
}

const confirmForm = (page: Page) =>
  page.locator(PANEL).getByRole("form", { name: "Подтверждение оплаты" });
const memoForm = (page: Page) =>
  page.locator(PANEL).getByRole("form", { name: "Оплата служебной записки" });

test.describe("Счета и оплаты: бухгалтер", () => {
  test.skip(({ isMobile }) => isMobile, "сценарии на десктопе; телефон — блок @mobile");

  test("список по вкладкам со статусами словами, числа на вкладках, поиск", async ({ page }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openPayments(page);

    const status = page.getByRole("radiogroup", { name: "Статус счёта" });
    const pick = (name: string) => status.getByText(name, { exact: false }).click();
    await expect(status.getByRole("radio", { name: "Ждут оплаты · 2" })).toBeChecked();
    await expect(status.getByText("К выставлению · 1")).toBeVisible();
    await expect(status.getByText("Оплаты на подтверждение · 1")).toBeVisible();
    await expect(status.getByText("Просрочены · 1")).toBeVisible();
    await expect(
      page.locator(".pf-shell-tabs").getByRole("link", { name: "Заявки на оплату" }),
    ).toBeVisible();

    // «Ждут оплаты»: выставленный и частично оплаченный; остаток виден
    await expect(page.getByRole("row")).toHaveCount(1 + 2);
    await expect(row(page, "СЧ-2026/142").getByText("Выставлен")).toBeVisible();
    await expect(row(page, "СЧ-2026/147").getByText("Оплачен частично")).toBeVisible();
    await expect(row(page, "СЧ-2026/147").getByText(/остаток 30\s000\s000/)).toBeVisible();
    await settledScreenshot(page, "list-awaiting");
    await expectNoViolations(page, "список: Ждут оплаты");

    await pick("Просрочены");
    await expect(row(page, "СЧ-2026/144").getByText("Просрочен", { exact: true })).toBeVisible();
    await expect(row(page, "СЧ-2026/144").getByText("просрочен на 8 дн.")).toBeVisible();
    await settledScreenshot(page, "list-overdue");

    await pick("К выставлению");
    await expect(row(page, "СЧ-2026/143").getByText("Не выставлен")).toBeVisible();

    await pick("Оплаты на подтверждение");
    await expect(row(page, "СЧ-2026/145").getByText("Оплата на проверке")).toBeVisible();
    await settledScreenshot(page, "list-proofs");
    await expectNoViolations(page, "список: Оплаты на подтверждение");

    await pick("Все счета");
    await expect(page.getByRole("row")).toHaveCount(1 + 6);
    const search = page.getByRole("textbox", { name: "Поиск по номеру счёта или клиенту" });
    await search.fill("пример");
    await search.press("Enter");
    await expect(page.getByRole("row")).toHaveCount(1 + 1);
    await expect(row(page, "СЧ-2026/144")).toBeVisible();
  });

  test("платёжка клиента → сверка с выпиской → «Подтвердить оплату» → счёт «Оплачен» и ушёл с вкладки", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openPayments(page, "?show=proofs");

    // клик по строке — счёт в боковом окне без перехода
    await row(page, "СЧ-2026/145").getByText("ООО «Север-Путь»").click();
    const panel = page.locator(PANEL);
    await expect(panel.getByRole("heading", { level: 3, name: "СЧ-2026/145" })).toBeVisible();
    await expect(page).toHaveURL(/\/eds\/payments\?/);

    // платёжка: файл, откуда пришла, когда; «Что произойдёт»; главная кнопка
    const form = confirmForm(page);
    await expect(panel.getByText(/Откуда: Кабинет клиента/)).toBeVisible();
    // «Я оплатил» в кабинете (B-CABFIX-1): комментарий клиента к платёжке виден бухгалтеру
    const note = panel.getByText(
      "Комментарий клиента: Оплатили из двух счетов, вторая часть — завтра",
    );
    await expect(note).toBeVisible();
    await note.scrollIntoViewIfNeeded();
    await settledScreenshot(page, "card-proof-from-client");
    await panel.getByRole("heading", { level: 3, name: "СЧ-2026/145" }).scrollIntoViewIfNeeded();
    await expect(
      panel.getByRole("link", { name: "Скачать платёжное поручение платёжка-0127.pdf" }),
    ).toBeVisible();
    await expect(form.getByRole("radio", { name: "платёжка-0127.pdf" })).toBeChecked();
    await expect(form.getByLabel(/Сумма по выписке/)).toHaveValue(/^28\s000\s000$/);
    await expect(form.getByRole("button", { name: "Подтвердить оплату" })).toBeEnabled();
    await settledScreenshot(page, "card-proof");
    await expectNoViolations(page, "карточка счёта с платёжкой");

    await form.getByLabel("Номер операции банка").fill("BANK-8841");
    await form.getByRole("button", { name: "Подтвердить оплату" }).click();
    await confirmDialog(page);

    await expect(page.getByText(/Оплата подтверждена: 28\s000\s000/)).toBeVisible();
    await expect(page.getByRole("heading", { name: "Оплат на подтверждение нет" })).toBeVisible();

    // счёт в «Все счета» — «Оплачен»
    await openPayments(page, "?show=all");
    await expect(row(page, "СЧ-2026/145").getByText("Оплачен")).toBeVisible();
    await row(page, "СЧ-2026/145")
      .getByRole("link", { name: "Открыть карточку счёта: СЧ-2026/145" })
      .click();
    await expect(page.getByRole("heading", { level: 1, name: "СЧ-2026/145" })).toBeVisible();
    const payments = page.getByRole("table", { name: "Оплаты по счёту" });
    await expect(payments.getByText("BANK-8841")).toBeVisible();
    // журнал — «История» бокового окна, не блок в центре (ЕД-7)
    await page.locator(PANEL).getByRole("tab", { name: "История" }).click();
    await expect(page.getByRole("list", { name: "Журнал счёта" })).toContainText(
      "Оплата подтверждена",
    );
    await settledScreenshot(page, "card-paid");
    await expectNoViolations(page, "карточка оплаченного счёта");
  });

  test("частичная оплата: остаток виден, счёт «Частично оплачен»; сумма больше остатка — словами; затем остаток", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openPayments(page);
    await row(page, "СЧ-2026/142").getByText("ООО «Демо-Трейд»").click();
    const form = confirmForm(page);
    const amount = form.getByLabel(/Сумма по выписке/);
    await expect(amount).toHaveValue(/^112\s000\s000$/);

    // больше остатка: ответ словами, введённое остаётся
    await amount.fill("112000001.00");
    await form.getByRole("button", { name: "Подтвердить оплату" }).click();
    await confirmDialog(page);
    await expect(form.getByText(/Не сохранено: сумма больше остатка по счёту/)).toBeVisible();
    await expect(amount).toHaveValue("112000001.00");

    // «Частичная оплата»: кнопка меняет слова, «Что произойдёт» показывает остаток
    await form.getByRole("button", { name: "Частичная оплата" }).click();
    await expect(amount).toBeFocused();
    await amount.fill("40 000 000");
    await settledScreenshot(page, "partial-form");
    await form.getByRole("button", { name: "Подтвердить частичную оплату" }).click();
    await confirmDialog(page);

    await expect(page.getByText(/Частичная оплата подтверждена/)).toBeVisible();
    await expect(row(page, "СЧ-2026/142").getByText("Оплачен частично")).toBeVisible();
    await expect(row(page, "СЧ-2026/142").getByText(/остаток 72\s000\s000/)).toBeVisible();

    // остаток закрывает счёт
    await row(page, "СЧ-2026/142").getByText("ООО «Демо-Трейд»").click();
    const next = confirmForm(page);
    await expect(next.getByLabel(/Сумма по выписке/)).toHaveValue(/^72\s000\s000$/);
    await next.getByRole("button", { name: "Подтвердить оплату" }).click();
    await confirmDialog(page);
    await expect(page.getByText(/Оплата подтверждена: 72\s000\s000/)).toBeVisible();
    await expect(page.getByRole("row", { name: /СЧ-2026\/142/ })).toHaveCount(0);
  });

  test("«Запросить платёжное поручение»: шаблон сообщения клиенту и отметка; «Приложить платёжное поручение»", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openPayments(page);
    await row(page, "СЧ-2026/142").getByText("ООО «Демо-Трейд»").click();
    const panel = page.locator(PANEL);

    await panel.getByRole("button", { name: "Запросить платёжное поручение" }).click();
    await expect(panel.getByLabel("Текст сообщения")).toHaveValue(/по счёту СЧ-2026\/142 на сумму/);
    await expect(panel.getByText(/Скопируйте текст, отправьте его клиенту/)).toBeVisible();
    await panel.getByRole("button", { name: "Отметить: платёжное поручение запросили" }).click();
    await expect(
      page.getByText("Запрос платёжного поручения отмечен в журнале счёта"),
    ).toBeVisible();
    await expect(panel.getByText(/Платёжное поручение запросили/)).toBeVisible();
    await settledScreenshot(page, "request-proof");

    // открыта одна форма: вторая кнопка закрывает первую
    await panel.getByRole("button", { name: "Приложить платёжное поручение" }).click();
    await expect(panel.getByLabel("Текст сообщения")).toBeHidden();
    await pickFiles(panel.getByLabel("Файл платёжного поручения"), {
      name: "pp-142.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4 demo"),
    });
    await panel.getByRole("button", { name: "Приложить", exact: true }).click();
    await expect(page.getByText("Платёжное поручение приложено")).toBeVisible();
    await expect(
      panel.getByRole("link", { name: "Скачать платёжное поручение pp-142.pdf" }),
    ).toBeVisible();
    // счёт переехал на вкладку «Оплаты на подтверждение»
    await openPayments(page, "?show=proofs");
    await expect(row(page, "СЧ-2026/142").getByText("Оплата на проверке")).toBeVisible();
  });

  test("записка к оплате → «Оплачено» (дата, сумма, платёжка) → в оплаченных", async ({ page }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openPayments(page, "?show=memos");

    const first = row(page, "СЗ-2026/015");
    await expect(first.getByText("Передана на оплату")).toBeVisible();
    await expect(first.getByText("Приложен")).toBeVisible();
    await settledScreenshot(page, "memos-list");
    await expectNoViolations(page, "записки к оплате");

    await first.getByText("Оплата командировочных расходов").click();
    const panel = page.locator(PANEL);
    await expect(panel.getByRole("heading", { level: 3, name: "СЗ-2026/015" })).toBeVisible();
    await expect(panel.getByRole("link", { name: "Скачать счёт-аренда.pdf" })).toBeVisible();
    const form = memoForm(page);
    await expect(form.getByLabel(/Сумма оплаты/)).toHaveValue(/^4\s200\s000$/);
    await pickFiles(form.getByLabel(/Платёжное поручение/), {
      name: "pp-015.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4 demo"),
    });
    await settledScreenshot(page, "memo-card");
    await expectNoViolations(page, "записка к оплате с формой «Оплачено»");
    await form.getByRole("button", { name: "Оплачено" }).click();
    await confirmDialog(page);

    await expect(page.getByText("Записка СЗ-2026/015 оплачена")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Записок к оплате нет" })).toBeVisible();
    await page
      .getByRole("radiogroup", { name: "Какие записки показать" })
      .getByText("Оплаченные")
      .click();
    await expect(row(page, "СЗ-2026/015").getByText(/Оплачена/)).toBeVisible();
    // окно поверх списка закрывает правые столбцы (ORCHESTRATOR §3 п. 18): сначала скрыть его
    await page.getByRole("button", { name: "Скрыть боковое окно" }).click();
    await row(page, "СЗ-2026/015")
      .getByRole("link", { name: "Открыть записку СЗ-2026/015" })
      .click();
    await expect(page.getByRole("heading", { level: 1, name: "СЗ-2026/015" })).toBeVisible();
    await page.locator(PANEL).getByRole("tab", { name: "История" }).click();
    await expect(page.getByRole("list", { name: "Журнал записки" })).toContainText("Оплачена");
  });
});

test.describe("Счета и оплаты: чтение и закрытые роли", () => {
  test.skip(({ isMobile }) => isMobile, "сценарии на десктопе");

  test("итоги стоят в одну линию со столбцом «Сумма»; остаток не выходит из своего столбца", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, "/eds/payments/144");
    const amountRight = async (amount: Locator) =>
      Math.abs(
        (await textEdges(amount)).right -
          (await textEdges(page.locator(".pf-table-totals dd").last())).right,
      );
    const cell = page
      .getByRole("table", { name: "Позиции счёта" })
      .locator("tbody tr")
      .first()
      .locator("td")
      .last();
    await expect(cell).toBeVisible();
    expect(await amountRight(cell)).toBeLessThanOrEqual(1);
    await page.setViewportSize({ width: 390, height: 844 });
    const listed = page.getByRole("list", { name: "Позиции счёта" }).locator("dd").last();
    await expect(listed).toBeVisible();
    expect(await amountRight(listed)).toBeLessThanOrEqual(1);

    await page.setViewportSize({ width: 1280, height: 900 });
    await openPayments(page, "?show=all&payment=146&tab=payment&panel=open");
    const balance = page
      .getByRole("table")
      .getByText(/^остаток/)
      .first();
    await expect(balance).toBeVisible();
    const column = balance.locator("xpath=ancestor::td");
    const box = (await column.boundingBox()) ?? { x: Number.NaN, width: Number.NaN };
    const text = await textEdges(balance);
    expect(text.left).toBeGreaterThanOrEqual(box.x);
    expect(text.right).toBeLessThanOrEqual(box.x + box.width);
  });

  test("строка счёта: дробное количество с единицей (ADR-0027)", async ({ page }) => {
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, "/eds/payments/144");
    const lines = page.getByRole("table", { name: "Позиции счёта" });
    await expect(
      lines.getByRole("row", { name: /Насос Н65/ }).getByText("12,5 т", { exact: true }),
    ).toBeVisible();
    await settledScreenshot(page, "invoice-lines");
    await expectNoViolations(page, "карточка счёта: позиции");
    await page.setViewportSize({ width: 390, height: 844 });
    // на телефоне строки списком: колонки «Цена» и «Сумма» не обрезаются
    const rows = page.getByRole("list", { name: "Позиции счёта" });
    await expect(rows.getByText("12,5\u00a0т", { exact: true })).toBeVisible();
    await settledScreenshot(page, "invoice-lines");
  });

  test("директор читает: список и карточка счёта без формы «Подтвердить оплату»", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await openPayments(page);
    await expect(page.getByRole("table", { name: "Счета" })).toBeVisible();
    await page.getByRole("link", { name: "Показать счёт СЧ-2026/142 в боковом окне" }).click();
    await expect(
      page.locator(PANEL).getByRole("heading", { name: "Только просмотр" }),
    ).toBeVisible();
    await expect(confirmForm(page)).toHaveCount(0);
    await expect(
      page.locator(PANEL).getByRole("button", { name: "Подтвердить оплату" }),
    ).toHaveCount(0);
    await settledScreenshot(page, "director-readonly");
    await expectNoViolations(page, "директор: счёт только для чтения");
  });

  test("менеджер читает: счета видны без формы, записки видны без кнопки «Оплачено»", async ({
    page,
  }) => {
    await loginAndWait(page, "manager@demo.example");
    await openPayments(page);
    await expect(page.getByRole("table", { name: "Счета" })).toBeVisible();
    await expectNoViolations(page, "менеджер: счета только для чтения");

    await page.getByRole("link", { name: "Заявки на оплату" }).click();
    await row(page, "СЗ-2026/015").getByText("Оплата командировочных расходов").click();
    await expect(
      page.locator(PANEL).getByRole("heading", { name: "Только просмотр" }),
    ).toBeVisible();
    await expect(memoForm(page)).toHaveCount(0);
  });

  test("снабженец: раздела «Счета и оплаты» нет — «Нет доступа»", async ({ page }) => {
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/eds/payments");
    await expect(page.getByRole("heading", { name: "Нет доступа" })).toBeVisible();
    await expect(page.getByRole("table", { name: "Счета" })).toHaveCount(0);
    await expectNoViolations(page, "снабженец: нет доступа");
  });
});

test.describe("Счета и оплаты на телефоне @mobile", () => {
  test("@mobile список карточками; строка открывает лист «Оплата» на весь экран с кнопкой внизу", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, "/eds/payments");
    await expect(page.getByRole("list", { name: "Счета" })).toBeVisible();
    await settledScreenshot(page, "mobile-list");
    await expectNoViolations(page, "телефон: список счетов");

    await page.getByRole("link", { name: "Показать счёт СЧ-2026/142 в боковом окне" }).click();
    const sheet = page.getByRole("dialog", { name: /^Оплата/ });
    await expect(sheet.getByRole("form", { name: "Подтверждение оплаты" })).toBeVisible();
    const viewport = page.viewportSize();
    const box = await sheet.boundingBox();
    expect(box?.width).toBeGreaterThanOrEqual((viewport?.width ?? 0) - 1);
    expect(box?.height).toBeGreaterThanOrEqual((viewport?.height ?? 0) - 1);
    await expect(sheet.getByRole("button", { name: "Подтвердить оплату" })).toBeInViewport();
    await settledScreenshot(page, "mobile-card");
    await expectNoViolations(page, "телефон: лист «Оплата»");

    await sheet.getByRole("button", { name: "Закрыть" }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });

  test("@mobile записки к оплате: карточки и лист «Оплачено»", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, "/eds/payments?show=memos");
    await expect(page.getByRole("list", { name: "Заявки на оплату" })).toBeVisible();
    await settledScreenshot(page, "mobile-memos");
    await expectNoViolations(page, "телефон: записки к оплате");

    await page.getByRole("link", { name: "Показать записку СЗ-2026/015 в боковом окне" }).click();
    const sheet = page.getByRole("dialog", { name: /^Оплата/ });
    await expect(sheet.getByRole("form", { name: "Оплата служебной записки" })).toBeVisible();
    await expect(sheet.getByRole("button", { name: "Оплачено" })).toBeVisible();
    await settledScreenshot(page, "mobile-memo-card");
    await expectNoViolations(page, "телефон: лист «Оплачено»");
  });
});
