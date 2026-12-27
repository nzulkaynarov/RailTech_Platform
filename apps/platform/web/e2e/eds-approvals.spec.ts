import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import {
  loginAndWait,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
  confirmDialog,
  confirmSend,
} from "./support/app";

// EDS · «КП на одобрение» и «На согласовании» на MSW (D1-4): сценарий директора целиком — КП на одобрение → карточка → «Одобрить
// КП → отправить клиенту» (каналы) → в «Моём шаге» его больше нет; КП с незелёным чек-листом — кнопка неактивна с подписью;
// «Вернуть на доработку»; записка → «Согласовать», «Отклонить» с комментарием; менеджер видит КП без маржи и без кнопок решения;
// axe (WCAG 2.1 AA); на 390 px «Одобрение» и «Согласование» — лист на весь экран с кнопками внизу (@mobile).
const PANEL = "#pf-context-panel";
// ЕД-7: форма решения — блок в центре карточки
const CENTER = ".pf-dec-center";
const APPROVE = "Одобрить КП";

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

const quoteForm = (page: Page) => page.locator(CENTER).getByRole("form", { name: "Одобрение КП" });
const memoForm = (page: Page) =>
  page.locator(CENTER).getByRole("form", { name: "Согласование документа" });

test.describe("КП на одобрение: директор", () => {
  test.skip(({ isMobile }) => isMobile, "сценарии на десктопе; телефон — блок @mobile");

  test("карточка КП → «Одобрить КП» с каналами", async ({ page }) => {
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/115" })).toBeVisible();
    await expect(page.getByText("На одобрении").first()).toBeVisible();
    const steps = page.getByRole("list", { name: "Путь заявки ЗВ-2026-104" });
    await expect(steps.getByRole("listitem")).toHaveCount(7);
    await expect(steps.locator('[aria-current="step"]')).toContainText("КП");
    const lines = page.getByRole("table", { name: "Состав КП" });
    await expect(lines.getByRole("row")).toHaveCount(1 + 2);
    await expect(lines.getByText("Привод задвижки ЭП-6")).toBeVisible();
    await expect(page.getByText("Итого с НДС")).toBeVisible();
    // внутренний блок — только роли с `cost_margin`
    const internal = page.getByRole("region", { name: "Внутренние данные" });
    await expect(internal.getByText("Себестоимость")).toBeVisible();
    await expect(internal.getByText("17,6 %")).toBeVisible();
    await expect(internal.getByText("Клиент получит PDF без этих полей.")).toBeVisible();
    await expect(page.getByRole("link", { name: "ВХ-104/26" })).toBeVisible();

    // «Одобрение»: чек-лист с датой и автором, каналы, «Что произойдёт»
    const form = quoteForm(page);
    const checklist = form.getByRole("list", { name: "Чек-лист одобрения" });
    await expect(checklist.getByRole("listitem")).toHaveCount(4);
    await expect(checklist.getByText("Демо Снабженцев")).toBeVisible();
    await expect(form.getByRole("checkbox", { name: "Telegram-бот" })).toBeChecked();
    await expect(form.getByRole("checkbox", { name: "Почта" })).toBeChecked();
    await expect(form.getByRole("button", { name: APPROVE })).toBeEnabled();
    await expect(form.getByRole("button", { name: "Вернуть на доработку" })).toBeDisabled();
    await settledScreenshot(page, "card-approval");
    await expectNoViolations(page, "карточка КП с «Одобрением»");

    // канал «Почта» снят — в «Что произойдёт» его нет
    await form.getByRole("checkbox", { name: "Почта" }).uncheck();
    await form.getByRole("button", { name: APPROVE }).click();
    await settledScreenshot(page, "confirm-dialog");
    await confirmSend(page);

    await expect(page.getByText(/КП КП-2026\/115 одобрено: OUT-/)).toBeVisible();
    // решённое КП говорит о себе статусом в шапке: формы в центре больше нет
    await expect(quoteForm(page)).toHaveCount(0);
    await expect(page.getByText("OUT-042/26").first()).toBeVisible();
    // D17G-2: отчёт по каналам в карточке — Telegram и кабинет ушли, почту не выбирали (можно отправить)
    const report = page.getByRole("list", { name: "Каналы отправки" });
    await expect(report.getByText("Telegram-бот — отправлено")).toBeVisible();
    await expect(report.getByText("Кабинет — опубликовано")).toBeVisible();
    await expect(report.getByText("Почта — не выбрано при одобрении")).toBeVisible();
    await settledScreenshot(page, "approved");
  });

  test("отправленное КП: комментарий клиента из кабинета виден в карточке (B-CABFIX-1)", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/113")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/113" })).toBeVisible();
    // ЕД-7: комментарии клиента — вкладка «Обсуждение» бокового окна
    await page.locator(PANEL).getByRole("tab", { name: "Обсуждение" }).click();
    const comments = page.getByRole("list", { name: "Комментарии клиента к КП" });
    await expect(comments).toContainText("Можно разбить поставку насосов на две партии по 1000 т?");
    await expect(comments).toContainText("Алия Демо");
    await comments.scrollIntoViewIfNeeded();
    await expect(comments).toBeInViewport();
    await settledScreenshot(page, "quote-client-comments");
    await expectNoViolations(page, "карточка КП с комментарием клиента");
    await page.setViewportSize({ width: 390, height: 844 });
    // телефон: окно открывается кнопкой или ссылкой — «Обсуждение» в нём
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/113")}?panel=open&tab=chat`);
    await comments.scrollIntoViewIfNeeded();
    await expect(comments).toBeInViewport();
    await settledScreenshot(page, "quote-client-comments");
    await expectNoViolations(page, "карточка КП с комментарием клиента, 390 px");
  });

  test("КП с незелёным чек-листом: «Одобрить» неактивна и подписана, какой пункт не зелёный; «Вернуть на доработку» с комментарием", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/116")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/116" })).toBeVisible();

    // СОПОСТ-1: слова клиента и расхождение чисел видны согласующему
    const lines = page.getByRole("table", { name: "Состав КП" });
    await expect(lines.getByText("Слова клиента: Кронштейн монтажный, длина 400 мм")).toBeVisible();
    await expect(lines.getByText("Не совпадает мм: клиент 400, каталог 350")).toBeVisible();
    await settledScreenshot(page, "card-line-mismatch");

    const form = quoteForm(page);
    const approve = form.getByRole("button", { name: APPROVE });
    await expect(approve).toBeDisabled();
    await expect(
      form.getByText("Одобрить нельзя: нет визы гл. инженера, маржа ниже порога резолюции."),
    ).toBeVisible();
    await expect(approve).toHaveAccessibleDescription(/нет визы гл\. инженера/);
    // канал «Кабинет» недоступен у этой компании
    await expect(form.getByRole("checkbox", { name: "Кабинет" })).toBeDisabled();
    await expect(form.getByText("Недоступен: клиент ещё не в кабинете.")).toBeVisible();
    await settledScreenshot(page, "blocked");
    await expectNoViolations(page, "неактивная кнопка с подписью");

    // возврат: комментарий обязателен
    const back = form.getByRole("button", { name: "Вернуть на доработку" });
    await expect(back).toBeDisabled();
    await expect(form.getByText("Кнопка неактивна, пока нет комментария.")).toBeVisible();
    await form.getByLabel("Комментарий").fill("Нужна виза гл. инженера и пересчёт маржи.");
    await expect(back).toBeEnabled();
    await back.click();

    await expect(page.getByText("КП КП-2026/116 возвращено на доработку")).toBeVisible();
    await expect(quoteForm(page)).toHaveCount(0);
    // решение с комментарием — в ленте «Маршрут»
    await page.locator(PANEL).getByRole("tab", { name: "Маршрут" }).click();
    await expect(
      page.locator(PANEL).getByText("Нужна виза гл. инженера и пересчёт маржи."),
    ).toBeVisible();
  });

  test("срок клиента просрочен — предупреждение, не блок: КП одобряется с отметкой; почта недоступна без e-mail", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/117")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/117" })).toBeVisible();

    const form = quoteForm(page);
    await expect(form.getByText(/Срок клиента просрочен на \d+\s(день|дня|дней)/)).toBeVisible();
    await expect(form.getByText(/Одобрить можно: в журнале появится отметка/)).toBeVisible();
    await expect(form.getByRole("checkbox", { name: "Почта" })).toBeDisabled();
    await expect(form.getByText("Недоступна: нет e-mail у контакта.")).toBeVisible();
    const approve = form.getByRole("button", { name: APPROVE });
    await expect(approve).toBeEnabled();
    await settledScreenshot(page, "late");
    await approve.click();

    await expect(page.getByText("Одобрено с опозданием")).toBeVisible();
  });

  test("КП уже решено другим директором — понятное сообщение, карточка обновляется", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
    const form = quoteForm(page);
    await expect(form).toBeVisible();
    // другой директор вернул КП, пока форма открыта
    await page.evaluate(`fetch("/api/v1/eds/quotes/40000000-0000-4000-8000-000000000115/decision", {
      method: "POST", headers: { "content-type": "application/json", "x-csrf-token": "x" },
      body: JSON.stringify({ decision: "return", comment: "дубль" })
    })`);
    await form.getByRole("button", { name: APPROVE }).click();
    await confirmSend(page);

    const said = page.getByRole("dialog", { name: "Решение не сохранено" });
    await expect(said.getByText(/^КП уже вернули на доработку: .+\.$/)).toBeVisible();
    await expect(said.getByText("Этим нажатием ничего не отправлено.")).toBeVisible();
    await expect(said.getByRole("button", { name: "Открыть заново" })).toHaveCount(0);
    await expect(quoteForm(page)).toHaveCount(0);
    await expectNoViolations(page, "КП уже решено другим директором");
    await settledScreenshot(page, "decided-by-other");
  });
});

test.describe("КП на одобрение: данные ERP", () => {
  test.skip(({ isMobile }) => isMobile, "сценарии на десктопе");

  test("ERP не ответил: «Одобрить» неактивна с подписью, виден итог снимка; «Вернуть» доступно", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/118")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/118" })).toBeVisible();

    await expect(page.getByText("Часть данных не загрузилась. Повторите позже.")).toBeVisible();
    await expect(page.getByText(/Состав КП не получен/)).toBeVisible();
    await expect(page.getByText("Итог по снимку КП")).toBeVisible();
    const form = quoteForm(page);
    const approve = form.getByRole("button", { name: APPROVE });
    await expect(approve).toBeDisabled();
    await expect(form.getByText("Нет данных КП — обновите карточку.")).toBeVisible();
    await expect(approve).toHaveAccessibleDescription(/Нет данных КП/);
    await settledScreenshot(page, "erp-down");
    await expectNoViolations(page, "ERP не ответил: карточка КП");
  });
});

test.describe("КП на одобрение: менеджер", () => {
  test.skip(({ isMobile }) => isMobile, "сценарии на десктопе");

  test("видит КП без себестоимости и маржи и без кнопок решения", async ({ page }) => {
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/115" })).toBeVisible();
    await expect(page.getByText(/^Только просмотр/).first()).toBeVisible();
    await expect(page.getByText(/Состав КП не получен/)).toBeVisible();
    await expect(page.getByText("Внутренние данные")).toHaveCount(0);
    await expect(page.getByText("Себестоимость")).toHaveCount(0);
    await expect(page.getByText(/17[.,]6/)).toHaveCount(0);
    await expect(page.getByRole("button", { name: APPROVE })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Вернуть на доработку" })).toHaveCount(0);
    await expect(page.getByRole("form", { name: "Одобрение КП" })).toHaveCount(0);
    await expect(
      page.locator(CENTER).getByRole("heading", { name: "КП ждёт решения" }),
    ).toBeVisible();
    await settledScreenshot(page, "manager-card");
    await expectNoViolations(page, "менеджер: карточка КП");
  });

  test("роль без раздела «КП на одобрение» получает экран «Нет доступа»", async ({ page }) => {
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);

    await expect(page.getByRole("heading", { name: "Нет доступа" })).toBeVisible();
    await expect(page.getByRole("table")).toHaveCount(0);
  });
});

test.describe("На согласовании: служебные записки", () => {
  test.skip(({ isMobile }) => isMobile, "сценарии на десктопе; телефон — блок @mobile");

  test("записка с суммой: карточка → «Согласовать» → документ идёт бухгалтеру", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/approvals/${encodeURIComponent("СЗ-2026/014")}`);
    await expect(page.getByRole("heading", { level: 1, name: "СЗ-2026/014" })).toBeVisible();
    await expect(page.getByText("Прошу согласовать оплату аренды склада")).toBeVisible();
    await expect(page.getByRole("link", { name: "Скачать файл счёт-аренда.pdf" })).toBeVisible();
    await page.locator(PANEL).getByRole("tab", { name: "Маршрут" }).click();
    const route = page.getByRole("list", { name: "Маршрут согласования" });
    await expect(route.getByRole("listitem")).toHaveCount(3);
    await expect(route).toContainText("Автор: Демо Менеджеров");
    await expect(route).toContainText("Бухгалтер");

    const form = memoForm(page);
    const back = form.getByRole("button", { name: "Вернуть на доработку" });
    const reject = form.getByRole("button", { name: "Отклонить" });
    await expect(back).toBeDisabled();
    await expect(reject).toBeDisabled();
    await expect(form.getByText(/кнопки неактивны, пока он пуст/)).toBeVisible();
    await settledScreenshot(page, "memo-card-agree");
    await expectNoViolations(page, "карточка документа с «Согласованием»");

    await form.getByRole("button", { name: "Согласовать" }).click();

    await confirmDialog(page);
    await expect(page.getByText("Документ согласован", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("Передана на оплату").first()).toBeVisible();
    // SC-8: the card names the agreed step by fact, not «you will be able to decide»
    await expect(page.getByText(/Вы согласовали .*Сейчас шаг: Бухгалтер\./).first()).toBeVisible();
    await settledScreenshot(page, "memo-agreed");
  });

  test("«Отклонить» и «Вернуть на доработку»: комментарий обязателен", async ({ page }) => {
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/approvals/${encodeURIComponent("ОТ-2026/009")}`);
    await expect(page.getByRole("heading", { level: 1, name: "ОТ-2026/009" })).toBeVisible();
    const form = memoForm(page);
    const reject = form.getByRole("button", { name: "Отклонить" });
    await expect(reject).toBeDisabled();
    await form.getByLabel("Комментарий").fill("Нужны данные по неликвиду.");
    await expect(reject).toBeEnabled();
    await reject.click();
    await confirmDialog(page);
    await expect(page.getByText("Документ отклонён", { exact: true }).first()).toBeVisible();
    await page.locator(PANEL).getByRole("tab", { name: "Маршрут" }).click();
    await expect(page.locator(PANEL).getByText("Нужны данные по неликвиду.").first()).toBeVisible();

    await spaGoto(page, `/eds/approvals/${encodeURIComponent("ЗЯ-2026/003")}`);
    const form2 = memoForm(page);
    await expect(form2.getByRole("button", { name: "Вернуть на доработку" })).toBeDisabled();
    await form2.getByLabel("Комментарий").fill("Укажите замещающего.");
    await form2.getByRole("button", { name: "Вернуть на доработку" }).click();
    await expect(
      page.getByText("Документ возвращён на доработку", { exact: true }).first(),
    ).toBeVisible();
  });

  test("автор без права решения видит свой документ в режиме чтения", async ({ page }) => {
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, `/eds/approvals/${encodeURIComponent("СЗ-2026/014")}`);
    await expect(page.getByRole("heading", { level: 1, name: "СЗ-2026/014" })).toBeVisible();
    await expect(page.getByText(/^Только просмотр/).first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Согласовать" })).toHaveCount(0);
    await expect(page.getByRole("form", { name: "Согласование документа" })).toHaveCount(0);
    await expect(
      page.locator(CENTER).getByRole("heading", { name: "Документ на согласовании" }),
    ).toBeVisible();
    await expectNoViolations(page, "автор: карточка документа");
  });
});

test.describe("На согласовании: бухгалтер", () => {
  test.skip(({ isMobile }) => isMobile, "сценарии на десктопе");

  test("записка на шаге бухгалтера: «Оплатить в «Финансы»» (EDS 0.5.0+, B-D24-5) и «Вернуть»", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, `/eds/approvals/${encodeURIComponent("СЗ-2026/015")}`);
    await expect(page.getByRole("heading", { level: 1, name: "СЗ-2026/015" })).toBeVisible();

    const form = memoForm(page);
    // «Принять к оплате» больше нет: шаг закрывает «Оплачено» — кнопка ведёт туда и объясняет почему
    await expect(form.getByRole("button", { name: "Принять к оплате" })).toHaveCount(0);
    const pay = form.getByRole("link", { name: "Оплатить в «Финансы»" });
    await expect(pay).toBeVisible();
    await expect(form.getByRole("button", { name: "Вернуть", exact: true })).toBeDisabled();
    await expect(form.getByRole("button", { name: "Согласовать" })).toHaveCount(0);
    await settledScreenshot(page, "accountant-agree");
    await expectNoViolations(page, "бухгалтер: «Согласование»");

    await pay.click();
    await expect(page).toHaveURL(/\/eds\/payments\?show=memos&memo=/);
    await expect(page.getByRole("form", { name: "Оплата служебной записки" })).toBeVisible();
  });
});

test.describe("Одобрение и согласование на телефоне @mobile", () => {
  test("@mobile КП: форма «Одобрение» — в центре карточки, окно открывать не нужно; старая ссылка ведёт к ней", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}?panel=open&tab=approve`);
    const form = quoteForm(page);
    await expect(form).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(page).not.toHaveURL(/panel=open|tab=approve/);
    for (const name of [APPROVE, "Вернуть на доработку"]) {
      await form.getByRole("button", { name }).scrollIntoViewIfNeeded();
      await expect(form.getByRole("button", { name })).toBeInViewport();
    }
    await settledScreenshot(page, "mobile-sheet");
    await expectNoViolations(page, "телефон: форма «Одобрение» в центре");

    await form.getByRole("button", { name: APPROVE }).click();

    await confirmSend(page);
    await expect(page.getByText(/КП КП-2026\/115 одобрено/)).toBeVisible();
    await expect(quoteForm(page)).toHaveCount(0);
  });

  test("@mobile КП: карточка, неактивная кнопка в форме с подписью", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/116")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/116" })).toBeVisible();
    await settledScreenshot(page, "mobile-card");
    await expectNoViolations(page, "телефон: карточка КП");

    const form = quoteForm(page);
    await form.scrollIntoViewIfNeeded();
    await expect(form.getByRole("button", { name: APPROVE })).toBeDisabled();
    await expect(form.getByText(/Одобрить нельзя: нет визы гл\. инженера/)).toBeVisible();
    await settledScreenshot(page, "mobile-blocked");
  });

  test("@mobile записка: форма «Согласование» — в центре карточки", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/approvals/${encodeURIComponent("СЗ-2026/014")}?panel=open&tab=agree`);
    const form = memoForm(page);
    await expect(form).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    for (const name of ["Согласовать", "Вернуть на доработку", "Отклонить"]) {
      await form.getByRole("button", { name }).scrollIntoViewIfNeeded();
      await expect(form.getByRole("button", { name })).toBeInViewport();
    }
    await settledScreenshot(page, "mobile-agree");
    await expectNoViolations(page, "телефон: форма «Согласование» в центре");

    await form.getByRole("button", { name: "Согласовать" }).click();

    await confirmDialog(page);
    await expect(page.getByText("Документ согласован", { exact: true }).first()).toBeVisible();
    await expect(memoForm(page)).toHaveCount(0);
    await settledScreenshot(page, "memo-agreed");
  });
});

test.describe("КП без каналов (Б-3)", () => {
  test("все каналы сняты — главная кнопка «Одобрить без отправки», на 1512, 1440 и 390", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    for (const width of [1512, 1440, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
      const form = quoteForm(page);
      for (const channel of ["Telegram-бот", "Кабинет", "Почта"]) {
        const box = form.getByRole("checkbox", { name: channel });
        if (await box.isChecked()) await box.uncheck();
      }
      const approve = form.getByRole("button", { name: "Одобрить без отправки" });
      await expect(approve).toBeEnabled();
      await approve.scrollIntoViewIfNeeded();
      await settledScreenshot(page, "approve-no-channels");
      await expectNoViolations(page, `КП без каналов, ${String(width)}`);
    }
  });
});
