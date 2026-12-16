import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// Переписка лида (D1-1, ЛИД-3) на MSW: сценарий менеджера целиком — карточка лида справа на вкладке «Переписка» → «Взять» →
// ответ «От себя» → «Telegram не ответил» и «Повторить» (текст в поле, без дубля) → «Заметка команде» → шаблон → «Подсказать
// ответ» → новое сообщение клиента приходит подсказкой потока без перезагрузки → «Показать раньше»; директор — только чтение;
// 390 px — карточка листом на весь экран с вкладками и кнопками внизу; axe (WCAG 2.1 AA).

const TELEGRAM_DOWN = "rt-pf-mock-telegram-down";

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

async function setFlag(page: Page, key: string, on: boolean): Promise<void> {
  await page.evaluate(
    on
      ? `window.localStorage.setItem(${JSON.stringify(key)}, "1")`
      : `window.localStorage.removeItem(${JSON.stringify(key)})`,
  );
}

async function openLead(page: Page, lead: string, tab = "dialog"): Promise<void> {
  // ЛИД-3: одна карточка лида справа; вкладка «Переписка» — `tab=dialog`
  await spaGoto(page, `/crm/leads?lead=${lead}&panel=open&tab=${tab}`);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
}

function composerField(page: Page) {
  return page.getByLabel(/^(Сообщение клиенту|Заметка для команды)$/);
}

test.describe("Переписка лида: менеджер", () => {
  test.skip(({ isMobile }) => isMobile, "сценарий на десктопе; 390 — отдельный сценарий @mobile");

  test("«Взять» → ответ, ошибка и «Повторить» → заметка → шаблон → подсказка → живое сообщение", async ({
    page,
  }) => {
    await loginAndWait(page, "manager@demo.example");
    await openLead(page, "L-2041");

    // «Взять»: лид у менеджера, бот молчит
    await expect(page.getByRole("heading", { level: 3, name: "Азиз Демо" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Записка передачи" })).toContainText(
      "Уточнить объём и прислать КП сегодня",
    );
    await settledScreenshot(page, "before-take");
    await page.getByRole("button", { name: "Взять", exact: true }).click();
    await expect(page.getByText("Лид у вас. Бот молчит, пока вы в диалоге.")).toBeVisible();
    await expect(page.getByText("Диалог ведёте вы")).toBeVisible();
    await expect(page.getByRole("link", { name: "Скачать Заявка-демо.pdf" })).toBeVisible();
    await expect(page.getByText("Уйдёт клиенту в Telegram")).toBeVisible();
    await settledScreenshot(page, "dialog");
    await expectNoViolations(page, "переписка");

    // «О лиде»: контакты и канал — на соседней вкладке той же карточки
    await page.getByRole("tab", { name: "О лиде" }).click();
    await expect(page.locator("#pf-context-panel")).toContainText("@aziz_demo");
    await page.getByRole("tab", { name: "Переписка" }).click();

    // «От себя»: Telegram не ответил → текст в поле, «Повторить» без дубля
    await setFlag(page, TELEGRAM_DOWN, true);
    await composerField(page).fill("Добрый день! Цена на 40 т — в КП сегодня до 17:00.");
    await page.getByRole("button", { name: "Отправить" }).click();
    const alert = page
      .getByRole("alert")
      .filter({ hasText: "Не отправлено: Telegram не ответил." });
    await expect(alert).toBeVisible();
    await expect(composerField(page)).toHaveValue(
      "Добрый день! Цена на 40 т — в КП сегодня до 17:00.",
    );
    await settledScreenshot(page, "send-error");
    await expectNoViolations(page, "ошибка отправки");
    await setFlag(page, TELEGRAM_DOWN, false);
    await alert.getByRole("button", { name: "Повторить" }).click();
    const sent = page.locator(".pf-msg-bubble", {
      hasText: "Добрый день! Цена на 40 т — в КП сегодня до 17:00.",
    });
    await expect(sent).toHaveCount(1);
    await expect(composerField(page)).toHaveValue("");

    // «Заметка команде»: клиенту не уходит
    await page.getByText("Заметка команде", { exact: true }).first().click();
    await expect(page.getByText("Увидит только команда")).toBeVisible();
    await composerField(page).fill("Клиент сравнивает с конкурентом — держать срок КП");
    await page.getByRole("button", { name: "Сохранить заметку" }).click();
    await expect(
      page.locator(".pf-msg-item--note", { hasText: "Клиент сравнивает с конкурентом" }),
    ).toBeVisible();

    // Шаблон и «Подсказать ответ» — в поле, отправляет человек
    await page.getByText("От себя", { exact: true }).click();
    await page.getByRole("combobox", { name: "Шаблон ответа" }).click();
    await page.getByTitle("Пришлю КП сегодня").click();
    await expect(composerField(page)).toHaveValue(
      /^Азиз Демо, добрый день! Пришлю коммерческое предложение/,
    );
    await composerField(page).fill("");
    await page.getByRole("button", { name: "Подсказать ответ" }).click();
    await expect(composerField(page)).toHaveValue(/Подготовлю коммерческое предложение/);
    await expect(page.getByText("Подсказка в поле — проверьте и отправьте сами")).toBeVisible();

    // Клиент пишет в бота: подсказка потока BFF → лента обновляется без перезагрузки и без опроса
    expect(
      await page.evaluate(
        "typeof window.__rtMockStreamCount === 'function' && window.__rtMockStreamCount()",
      ),
    ).toBeGreaterThan(0);
    await page.evaluate(
      `window.__rtMockClientWrites("L-2041", "А доставка до склада входит в цену?")`,
    );
    await expect(
      page.locator(".pf-msg-bubble", { hasText: "А доставка до склада входит в цену?" }),
    ).toBeVisible({ timeout: 2_000 });

    // История: «Показать раньше»
    await page.getByRole("button", { name: "Показать раньше" }).click();
    await expect(
      page.locator(".pf-msg-bubble", { hasText: /^Ранее: вопрос о поставке, часть 1$/ }),
    ).toBeVisible();
  });

  test("директор («Чужие лиды»): видит переписку и может взять лид (RESP-1)", async ({ page }) => {
    await loginAndWait(page, "director@demo.example");
    await openLead(page, "L-2041");
    await expect(page.getByRole("heading", { level: 3, name: "Азиз Демо" })).toBeVisible();
    await expect(page.getByText("Только просмотр.")).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Взять/ }).first()).toBeVisible();
    await expect(page.getByLabel("Сообщение клиенту")).toBeVisible();
    await expectNoViolations(page, "директор");
  });

  test("делопроизводитель: без «Взять» и ответа, с «Передать менеджеру» (D17G-1)", async ({
    page,
  }) => {
    await loginAndWait(page, "registrar@demo.example");
    await openLead(page, "L-2041");
    await expect(page.getByRole("heading", { level: 3, name: "Азиз Демо" })).toBeVisible();
    await expect(page.getByRole("button", { name: /^Взять/ })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Вернуть боту" })).toHaveCount(0);
    await expect(page.getByLabel("Сообщение клиенту")).toHaveCount(0);
    await expect(page.getByText(/^Ответ клиенту — менеджер\./)).toBeVisible();
    await expect(page.getByRole("button", { name: "Передать менеджеру: Азиз Демо" })).toBeVisible();
    await expectNoViolations(page, "делопроизводитель");
  });
});

// @mobile: проект mobile (Pixel 7, 390) гоняет только сценарии с этим тегом — экраны с адаптивной логикой.
test(
  "390: карточка листом — вкладки, поле ответа внизу, действия внизу",
  { tag: "@mobile" },
  async ({ page, isMobile }) => {
    test.skip(!isMobile, "узкий экран — проект mobile");
    await loginAndWait(page, "manager@demo.example");
    await openLead(page, "L-2050");
    const sheet = page.getByRole("dialog", { name: "Карточка лида" });
    await expect(sheet.getByRole("heading", { level: 3, name: "Отабек Демо" })).toBeVisible();
    await expect(composerField(page)).toBeVisible();
    await expect(page.getByText("Уйдёт клиенту в Telegram")).toBeVisible();
    const viewport = page.viewportSize();
    const send = await page.getByRole("button", { name: "Отправить" }).boundingBox();
    expect((send?.x ?? 0) + (send?.width ?? 0)).toBeLessThanOrEqual(viewport?.width ?? 0);
    await settledScreenshot(page, "dialog");
    await expectNoViolations(page, "переписка 390");

    await sheet.getByRole("tab", { name: "О лиде" }).click();
    await expect(sheet).toContainText("@otabek_demo");
    const close = await sheet.getByRole("button", { name: "Назад" }).boundingBox();
    const back = await sheet.getByRole("button", { name: "Вернуть боту" }).boundingBox();
    expect(close?.y ?? 0).toBeGreaterThan((viewport?.height ?? 0) * 0.5);
    expect(back?.y ?? 0).toBeGreaterThan((viewport?.height ?? 0) * 0.5);
    await settledScreenshot(page, "lead-sheet");
    await expectNoViolations(page, "о лиде 390");
    await sheet.getByRole("tab", { name: "Переписка" }).click();

    // Ошибка отправки на 390: текст в поле, «Повторить» рядом
    await setFlag(page, TELEGRAM_DOWN, true);
    await composerField(page).fill("Счёт пришлю до 17:00");
    await page.getByRole("button", { name: "Отправить" }).click();
    await expect(page.getByText("Не отправлено: Telegram не ответил.")).toBeVisible();
    await expect(composerField(page)).toHaveValue("Счёт пришлю до 17:00");
    await settledScreenshot(page, "send-error");
    await expectNoViolations(page, "ошибка отправки 390");
    await setFlag(page, TELEGRAM_DOWN, false);

    await sheet.getByRole("button", { name: "Назад" }).click();
    await expect(page.getByRole("dialog", { name: "Карточка лида" })).toHaveCount(0);
  },
);

async function phoneOnlyLead(page: Page, context: string, phone: boolean): Promise<void> {
  await loginAndWait(page, "manager@demo.example");
  await openLead(page, "L-2080");
  await expect(page.getByRole("heading", { level: 3, name: "Алишер Звонков" })).toBeVisible();
  await expect(page.getByText("Ответить можно только звонком")).toBeVisible();
  await expect(page.getByLabel("Сообщение клиенту")).toHaveCount(0);
  await expect(page.getByText("Уйдёт клиенту в Telegram")).toHaveCount(0);
  if (phone) {
    await expect(page.getByRole("link", { name: "Позвонить" })).toHaveAttribute(
      "href",
      "tel:+998900000080",
    );
  } else {
    await expect(page.getByRole("link", { name: "Позвонить" })).toHaveCount(0);
  }
  await settledScreenshot(page, "phone-only");
  await expectNoViolations(page, context);
  await page.getByRole("button", { name: "Записать звонок" }).click();
  await expect(composerField(page)).toHaveValue("Звонок: ");
  await expect(composerField(page)).toBeFocused();
}

// CH-1: поле ответа по каналу. Веб-лид только с телефоном — вместо поля «Позвонить» и «Записать звонок»; лид с почтой — после
// «Взять» ответ уходит письмом, «Вернуть боту» у него нет.
test.describe("Переписка лида: канал ответа (CH-1)", () => {
  test("веб-лид только с телефоном — «Позвонить» вместо поля", async ({ page, isMobile }) => {
    test.skip(isMobile, "390 — отдельный сценарий @mobile");
    await phoneOnlyLead(page, "только телефон", false);
  });

  test("390: веб-лид только с телефоном", { tag: "@mobile" }, async ({ page, isMobile }) => {
    test.skip(!isMobile, "узкий экран — проект mobile");
    await phoneOnlyLead(page, "только телефон 390", true);
  });

  test("лид с почтой — «Взять» и ответ письмом, «Вернуть боту» нет", async ({ page, isMobile }) => {
    test.skip(isMobile, "сценарий на десктопе");
    await loginAndWait(page, "manager@demo.example");
    await openLead(page, "L-2081");
    await expect(page.getByRole("heading", { level: 3, name: "Дильбар Почтова" })).toBeVisible();
    await page.getByRole("button", { name: "Взять", exact: true }).click();
    await expect(
      page.getByText("Уйдёт письмом на dilbar@example.org с почты компании"),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Вернуть боту" })).toHaveCount(0);
    await composerField(page).fill("Добрый день! Прайс пришлём сегодня.");
    await page.getByRole("button", { name: "Отправить" }).click();
    await expect(page.getByText("Добрый день! Прайс пришлём сегодня.").last()).toBeVisible();
    await settledScreenshot(page, "email");
    await expectNoViolations(page, "письмо");
  });
});
