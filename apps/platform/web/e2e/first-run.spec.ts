import { randomUUID } from "node:crypto";

import { type Locator, type Page, expect, test } from "@playwright/test";

import { openAvatarMenu, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// Первый запуск в Платформе на MSW (W13-A4, порядок — W13C-F1): экран до входа, администратор, подключение ERP, своя компания,
// баннер и мастер из пяти шагов, сотрудник без почты с одноразовым временным паролем. Код и пароли — случайные на каждый прогон.
const PANEL = "#pf-context-panel";
const SETUP_KEY = "rt-pf-mock-setup";
const WIDTHS = [1440, 390] as const;

const secret = (prefix: string) => `${prefix}-${randomUUID().replaceAll("-", "").slice(0, 12)}`;

/** Состояние мока до загрузки страницы: записывается один раз, перезагрузка его не затирает. */
async function seedSetup(page: Page, state: Record<string, unknown>): Promise<void> {
  const key = JSON.stringify(SETUP_KEY);
  const value = JSON.stringify(JSON.stringify(state));
  await page.addInitScript(
    `if (!window.localStorage.getItem(${key})) window.localStorage.setItem(${key}, ${value});`,
  );
}

const FRESH = { needsAdmin: false, code: "", fresh: true, companyCreated: false, done: {} };

async function freshInstall(page: Page, code: string): Promise<void> {
  await seedSetup(page, { ...FRESH, needsAdmin: true, code });
}

async function createAdmin(page: Page, code: string, password: string): Promise<void> {
  await page.getByLabel("Код первого запуска").fill(code);
  await page.getByLabel("Имя и фамилия").fill("Первая Админова");
  await page.getByLabel("Электронная почта администратора").fill("first.admin@demo.example");
  await page.getByLabel("Пароль", { exact: true }).fill(password);
  await page.getByLabel("Повторите пароль").fill(password);
  await page.getByRole("button", { name: "Создать администратора и войти" }).click();
  await expect(page).toHaveURL(/\/admin\/setup$/);
  await expect(page.getByRole("heading", { level: 2, name: "Ваша компания" })).toBeVisible();
}

const ERP_TITLE = "Подключение ERP";
const COMPANY_TITLE = "Ваша компания";

function stepCard(page: Page, title: string): Locator {
  return page
    .locator(".ant-card")
    .filter({ has: page.getByRole("heading", { level: 2, name: title }) });
}

/** Снимок карточки шага мастера для PR (docs/screens/w13c-f1): только если задан E2E_SCREENSHOT_DIR. */
async function cardShot(page: Page, title: string, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  const width = page.viewportSize()?.width ?? 0;
  await waitForMotionEnd(page);
  await page.waitForTimeout(300);
  await stepCard(page, title).screenshot({ path: `${dir}/w13c-f1-${name}-${String(width)}.png` });
}

/**
 * Шаг «ERP» на чистой установке (W15-H4): «Подключить ERP» открывает форму в боковом окне мастера — без перехода на
 * «Подключения»; после сопряжения окно закрывается и мастер сразу предлагает следующий шаг — форму своей компании.
 */
async function connectErp(page: Page): Promise<void> {
  await stepCard(page, ERP_TITLE).getByRole("link", { name: "Подключить ERP" }).click();
  await expect(page).toHaveURL(/\/admin\/setup\?step=erp/);
  await expect(page.getByRole("heading", { level: 1, name: "Первый запуск" })).toBeVisible();
  const panel = page.locator(PANEL);
  await expect(panel.getByRole("region", { name: "Шаг 2 из 10: ERP" })).toBeVisible();
  await expect(panel.getByText("Не подключена")).toBeVisible();
  await panel.getByRole("button", { name: "Подключить ERP" }).click();
  const pair = panel.getByRole("form", { name: "Подключить ERP" });
  await pair.getByLabel("Ваш пароль администратора").fill("demo-pass-1");
  await pair.getByRole("button", { name: "Подключить ERP" }).click();
  await expect(page.getByLabel("Название компании")).toBeVisible();
  await expect(page).toHaveURL(/\/admin\/setup\?panel=closed/);
}

/** Сообщение antd живёт несколько секунд: снимок ждёт, пока оно исчезнет, чтобы оно не закрывало шапку. */
async function toastsGone(page: Page): Promise<void> {
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 10_000 });
}

async function createCompany(page: Page): Promise<void> {
  await page.getByLabel("Название компании").fill("ООО Демо Профиль");
  await page.getByLabel("ИНН (необязательно)").fill("123456789");
  await page.getByRole("button", { name: "Создать компанию" }).click();
  await expect(page.getByText("Своя компания создана.")).toBeVisible();
}

async function inviteWithoutMail(page: Page, email: string): Promise<string> {
  await spaGoto(page, "/admin/org?invite=open&panel=open");
  const panel = page.locator(PANEL);
  await expect(
    panel.getByRole("heading", { level: 3, name: "Пригласить сотрудника" }),
  ).toBeVisible();
  await panel.getByRole("radio", { name: "Временным паролем, без почты" }).check();
  await panel.getByLabel("Имя и фамилия").fill("Тест Без Почты");
  await panel.getByLabel("Электронная почта").fill(email);
  await panel.getByRole("checkbox", { name: /^Снабженец/ }).check();
  await panel.getByRole("button", { name: "Создать и показать пароль" }).click();
  const field = panel.getByLabel("Временный пароль", { exact: true });
  await expect(field).toBeVisible();
  return field.inputValue();
}

test.describe("Первый запуск: полный путь", () => {
  test.skip(({ isMobile }) => isMobile, "сценарий на десктопе; ширины проверяет блок axe");

  test("код -> администратор -> компания -> баннер и пять шагов -> сотрудник без почты -> вход и смена пароля", async ({
    page,
    context,
    baseURL,
  }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: baseURL });
    const code = secret("code");
    const adminPassword = secret("adm");
    await freshInstall(page, code);

    // Вход ведёт на «Первый запуск»; неверный код — слова, форма остаётся
    await page.goto("/login");
    await expect(page).toHaveURL(/\/setup$/);
    await expect(page.getByRole("heading", { level: 1, name: "Первый запуск" })).toBeVisible();
    await page.getByLabel("Код первого запуска").fill("wrong-code");
    await page.getByLabel("Имя и фамилия").fill("Первая Админова");
    await page.getByLabel("Электронная почта администратора").fill("first.admin@demo.example");
    await page.getByLabel("Пароль", { exact: true }).fill(adminPassword);
    await page.getByLabel("Повторите пароль").fill(adminPassword);
    await page.getByRole("button", { name: "Создать администратора и войти" }).click();
    await expect(page.getByRole("alert")).toContainText("Код неверный");

    // Верный код: администратор создан, сессия открыта, мастер
    await createAdmin(page, code, adminPassword);
    await expect(page.getByText("Администратор создан: Первая Админова.")).toBeVisible();

    // ERP раньше компании: формы нет, «Проверить снова» нет — объяснение и ссылка на шаг ERP
    await expect(page.getByText("Сначала подключите ERP", { exact: true })).toBeVisible();
    await expect(page.getByLabel("Название компании")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Проверить снова" })).toHaveCount(0);
    await connectErp(page);
    await expect(page.getByText("ERP подключена.")).toBeVisible();
    await expect(page.getByText("Сначала подключите ERP", { exact: true })).toHaveCount(0);

    // Своя компания: ошибка поля от ERP, затем создание
    await page.getByLabel("Название компании").fill("ООО Демо Профиль");
    await page.getByLabel("ИНН (необязательно)").fill("000");
    await page.getByRole("button", { name: "Создать компанию" }).click();
    await expect(page.getByText("Компания с таким ИНН уже есть.")).toBeVisible();
    await createCompany(page);

    // Остальные шаги и «Права подписи» (СЦ-3); форма каждого — в боковом окне мастера, без перехода (W15-H4)
    const steps = page.getByRole("list", { name: "Шаги настройки" });
    await expect(steps.getByRole("listitem")).toHaveCount(5);
    await expect(page.getByText("Готово 1 из 5", { exact: true })).toBeVisible();
    await steps.getByRole("link", { name: "Подключить бота" }).click();
    await expect(page).toHaveURL(/\/admin\/setup\?step=bot/);
    await expect(page.getByRole("heading", { level: 1, name: "Первый запуск" })).toBeVisible();
    await expect(
      page.locator(PANEL).getByRole("region", { name: "Шаг 6 из 10: Telegram-бот" }),
    ).toBeVisible();

    // Баннер на других экранах Платформы
    await spaGoto(page, "/admin/org?view=list");
    const banner = page.getByRole("region", { name: "Настройка Платформы" });
    await expect(banner).toContainText(/Настройка Платформы: готово \d+ из 10/);
    // «Продолжить настройку» ведёт на сам следующий шаг, а не в начало мастера (СЦ-3)
    await expect(banner.getByRole("link", { name: "Продолжить настройку" })).not.toHaveAttribute(
      "href",
      "/admin/setup",
    );
    await spaGoto(page, "/admin/setup");
    await expect(page.getByRole("region", { name: "Настройка Платформы" })).toHaveCount(0);

    // Сотрудник без почты: пароль показан один раз, копируется, после «Готово» исчезает
    const email = "no.mail@demo.example";
    const temporary = await inviteWithoutMail(page, email);
    const panel = page.locator(PANEL);
    await expect(panel.getByText(/Пароль показан один раз/)).toBeVisible();
    await panel.getByRole("button", { name: "Копировать" }).click();
    await expect(panel.getByText("Пароль скопирован")).toBeVisible();
    expect(await page.evaluate<string>("navigator.clipboard.readText()")).toBe(temporary);
    await panel.getByRole("button", { name: "Готово: пароль передан" }).click();
    await expect(page).toHaveURL(/\/admin\/org\/[^/?]+$/);
    await expect(
      page.getByTestId("cap-page").getByRole("heading", { level: 1, name: "Тест Без Почты" }),
    ).toBeVisible();
    await expect(page.getByLabel("Временный пароль", { exact: true })).toHaveCount(0);
    await expect(page.getByText(temporary)).toHaveCount(0);
    expect(page.url()).not.toContain(temporary);
    await spaGoto(page, "/admin/org?view=list");
    await expect(page.getByRole("row", { name: /Тест Без Почты/ })).toContainText("Приглашён");

    // Шаг «Первый сотрудник» теперь сделан
    await spaGoto(page, "/admin/setup");
    await expect(page.getByText("Готово 2 из 5", { exact: true })).toBeVisible();
    await expect(
      steps.getByRole("listitem").filter({ hasText: "Первый сотрудник" }).getByText("Готово"),
    ).toBeVisible();

    // Сотрудник входит с временным паролем и обязан его сменить
    await openAvatarMenu(page);
    await page.getByRole("menuitem", { name: "Выйти" }).click();
    await expect(page).toHaveURL(/\/login/);
    await page.getByLabel("Электронная почта").fill(email);
    await page.getByLabel("Пароль").fill("не-тот-пароль");
    await page.getByRole("button", { name: "Войти" }).click();
    await expect(page.getByRole("alert")).toContainText("Неверная почта или пароль");
    await page.getByLabel("Пароль").fill(temporary);
    await page.getByRole("button", { name: "Войти" }).click();
    await expect(page).toHaveURL(/\/change-password$/);
    const own = secret("own");
    await page.getByLabel("Текущий пароль").fill(temporary);
    await page.getByLabel("Новый пароль", { exact: true }).fill(own);
    await page.getByLabel("Повторите новый пароль").fill(own);
    await page.getByRole("button", { name: "Сменить пароль" }).click();
    await expect(page).not.toHaveURL(/\/change-password$/);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    // Баннер настройки — только администратору
    await expect(page.getByRole("region", { name: "Настройка Платформы" })).toHaveCount(0);
  });

  test("компания без ERP: объяснение и ссылка на шаг ERP, формы и «Проверить снова» нет", async ({
    page,
  }) => {
    await seedSetup(page, FRESH);
    await page.goto("/login");
    await page.getByLabel("Электронная почта").fill("admin@demo.example");
    await page.getByLabel("Пароль").fill(secret("pw"));
    await page.getByRole("button", { name: "Войти" }).click();
    await expect(page).toHaveURL(/\/dashboard\/queue$/);
    await spaGoto(page, "/admin/setup");

    const company = stepCard(page, COMPANY_TITLE);
    await expect(company.getByText("Сначала подключите ERP", { exact: true })).toBeVisible();
    await expect(company.getByText("Ждёт ERP")).toBeVisible();
    await expect(company.getByLabel("Название компании")).toHaveCount(0);
    await expect(company.getByRole("button", { name: "Создать компанию" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Проверить снова" })).toHaveCount(0);

    // ссылка открывает шаг ERP в боковом окне мастера (W15-H4)
    await company.getByRole("link", { name: "Подключить ERP" }).click();
    await expect(page).toHaveURL(/\/admin\/setup\?step=erp&panel=open/);
    await expect(page.locator(PANEL).getByText("Не подключена")).toBeVisible();
  });

  test("«Скрыть» запоминается; когда всё сделано, баннера нет, а мастер говорит об этом словами", async ({
    page,
  }) => {
    await seedSetup(page, FRESH);
    await page.goto("/login");
    await page.getByLabel("Электронная почта").fill("admin@demo.example");
    await page.getByLabel("Пароль").fill(secret("pw"));
    await page.getByRole("button", { name: "Войти" }).click();
    await expect(page).toHaveURL(/\/dashboard\/queue$/);
    await spaGoto(page, "/admin/org?view=list");
    const banner = page.getByRole("region", { name: "Настройка Платформы" });
    await expect(banner).toBeVisible();

    await banner.getByRole("button", { name: "Скрыть до завтра: баннер настройки" }).click();
    await expect(banner).toHaveCount(0);
    await page.reload();
    await expect(page.getByRole("heading", { level: 1, name: "Сотрудники" })).toBeVisible();
    await expect(banner).toHaveCount(0);

    // Мастер остаётся по адресу; все шаги сделаны -> «Всё готово»
    const done = JSON.stringify({
      needsAdmin: false,
      code: "",
      fresh: true,
      companyCreated: true,
      cabinetUrl: "https://cabinet.example.uz",
      done: { bot: true, erp: true, mail: true, models: true, first_employee: true },
    });
    await page.evaluate(
      `window.localStorage.setItem(${JSON.stringify(SETUP_KEY)}, ${JSON.stringify(done)});
       window.localStorage.removeItem("rt-pf-setup-banner-hidden:u-demo-admin");`,
    );
    await page.reload();
    await spaGoto(page, "/admin/setup");
    // НАСТ-П1: шаги сохранены, но службы мок-стенда не подтверждены проверкой — «Всё готово» и «5 из 5» не пишем
    await expect(page.getByText("Всё готово: Платформа настроена.")).toHaveCount(0);
    await expect(page.getByText("Готово 5 из 5", { exact: true })).toHaveCount(0);
    await spaGoto(page, "/admin/org?view=list");
    await expect(page.getByRole("heading", { level: 1, name: "Сотрудники" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Настройка Платформы" })).toHaveCount(0);
  });

  test("директор баннера не видит, менеджер на мастере — «Нет доступа»", async ({ page }) => {
    await seedSetup(page, FRESH);
    await page.goto("/login");
    await page.getByLabel("Электронная почта").fill("director@demo.example");
    await page.getByLabel("Пароль").fill(secret("pw"));
    await page.getByRole("button", { name: "Войти" }).click();
    await expect(page).toHaveURL(/\/dashboard\/queue$/);
    await expect(page.getByRole("region", { name: "Настройка Платформы" })).toHaveCount(0);
    await spaGoto(page, "/admin/org?view=list");
    await expect(page.getByRole("heading", { level: 1, name: "Сотрудники" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Настройка Платформы" })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Пригласить сотрудника" })).toHaveCount(0);

    await openAvatarMenu(page);
    await page.getByRole("menuitem", { name: "Выйти" }).click();
    await page.getByLabel("Электронная почта").fill("manager@demo.example");
    await page.getByLabel("Пароль").fill(secret("pw"));
    await page.getByRole("button", { name: "Войти" }).click();
    await expect(page).not.toHaveURL(/\/login/);
    await spaGoto(page, "/admin/setup");
    await expect(page.getByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
  });
});

test.describe("Первый запуск: axe и скриншоты", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`экраны первого запуска на ${String(width)}: axe без нарушений`, async ({
      page,
      context,
      baseURL,
    }) => {
      await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: baseURL });
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      const code = secret("code");
      const password = secret("adm");
      await freshInstall(page, code);

      await page.goto("/setup");
      await expect(page.getByRole("heading", { level: 1, name: "Первый запуск" })).toBeVisible();
      await expectNoViolations(page, `setup ${String(width)}`);
      await settledScreenshot(page, "first-run-setup");

      await createAdmin(page, code, password);
      await expect(page.getByText("Сначала подключите ERP", { exact: true })).toBeVisible();
      await expectNoViolations(page, `wizard ${String(width)}`);
      await settledScreenshot(page, "first-run-wizard");
      await cardShot(page, ERP_TITLE, "wizard-erp-step");
      await cardShot(page, COMPANY_TITLE, "wizard-company-needs-erp");

      await stepCard(page, ERP_TITLE).getByRole("link", { name: "Подключить ERP" }).click();
      await expect(page.locator(PANEL).getByText("Не подключена")).toBeVisible();
      await page.locator(PANEL).getByRole("button", { name: "Подключить ERP" }).click();
      await expect(page.locator(PANEL).getByRole("form", { name: "Подключить ERP" })).toBeVisible();
      await expectNoViolations(page, `erp pair ${String(width)}`);
      await settledScreenshot(page, "w13c-f1-erp-pair");
      const pair = page.locator(PANEL).getByRole("form", { name: "Подключить ERP" });
      await pair.getByLabel("Ваш пароль администратора").fill("demo-pass-1");
      await pair.getByRole("button", { name: "Подключить ERP" }).click();
      // шаг сделан — окно мастера закрывается, следующий шаг — форма компании (W15-H4)
      await expect(page.getByLabel("Название компании")).toBeVisible();
      await expectNoViolations(page, `wizard after erp ${String(width)}`);
      await cardShot(page, COMPANY_TITLE, "wizard-company-after-erp");

      await createCompany(page);
      await toastsGone(page);
      await expectNoViolations(page, `wizard company ${String(width)}`);
      await settledScreenshot(page, "first-run-wizard-steps");

      await spaGoto(page, "/admin/org?view=list");
      await expect(page.getByRole("region", { name: "Настройка Платформы" })).toBeVisible();
      await expectNoViolations(page, `banner ${String(width)}`);
      await settledScreenshot(page, "first-run-banner");

      await inviteWithoutMail(page, "no.mail@demo.example");
      await expectNoViolations(page, `password ${String(width)}`);
      await settledScreenshot(page, "first-run-password");
      await page.locator(PANEL).getByRole("button", { name: "Готово: пароль передан" }).click();
      const person = page.getByTestId("cap-page");
      await expect(person.getByRole("heading", { level: 1, name: "Тест Без Почты" })).toBeVisible();

      await person.getByRole("button", { name: "Сбросить пароль" }).click();
      await person.getByRole("radio", { name: "Временным паролем" }).check();
      await expect(person.getByRole("group", { name: "Сброс пароля" })).toBeVisible();
      await expectNoViolations(page, `issue ${String(width)}`);
      await settledScreenshot(page, "first-run-issue-confirm");
    });
  }

  test("«Первый запуск» уже выполнен: экран отправляет ко входу", async ({ page }) => {
    await page.goto("/setup");
    await expect(
      page.getByRole("heading", { level: 1, name: "Первый запуск уже выполнен" }),
    ).toBeVisible();
    await expectNoViolations(page, "setup done");
    await page.getByRole("link", { name: "К входу" }).click();
    await expect(page).toHaveURL(/\/login$/);
  });
});

// D26G-6: «Выставить счёт» без р/с и МФО откажет — мастер показывает шаг «Реквизиты для счетов» (СЦ-3: ИНН, адрес и счёт) со статусом и
// ведёт в «Реквизиты и бланк», где над полями видно, что реквизитов нет. Снимки — docs/screens/d26g-4.
test.describe("Первый запуск: банковские реквизиты для счетов (D26G-6)", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`шаг «Реквизиты для счетов» → «Реквизиты и бланк» → «Готово», ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.goto("/login");
      await page.getByLabel("Электронная почта").fill("admin@demo.example");
      await page.getByLabel("Пароль").fill(secret("pw"));
      await page.getByRole("button", { name: "Войти" }).click();
      await expect(page).not.toHaveURL(/\/login/);
      await page.evaluate(`window.localStorage.setItem("rt-pf-mock-no-bank", "1")`);

      await spaGoto(page, "/admin/setup");
      const card = stepCard(page, "Реквизиты для счетов");
      await expect(card.getByText("Не сделано")).toBeVisible();
      await expect(
        card.getByText(/Без ИНН, юридического адреса и расчётного счёта счёт клиенту не выставить/),
      ).toBeVisible();
      await card
        .getByRole("link", { name: "Открыть «Реквизиты и бланк»" })
        .scrollIntoViewIfNeeded();
      await screenShot(page, "setup-bank-step");
      await expectNoViolations(page, `мастер: реквизиты ${String(width)}`);

      await card.getByRole("link", { name: "Открыть «Реквизиты и бланк»" }).click();
      await expect(page).toHaveURL(/\/admin\/company\?section=bank$/);
      // Счета — список (решение владельца 2026-11-11): основной счёт в сумах добавляется в разделе «Банковские счета».
      await expect(page.getByText(/Нет основного счёта в сумах/)).toBeVisible();
      await screenShot(page, "company-bank-missing");
      await expectNoViolations(page, `компания: реквизитов нет ${String(width)}`);
      await page.getByRole("button", { name: "Добавить счёт" }).first().click();
      const dialog = page.getByRole("region", { name: "Новый банковский счёт" });
      await dialog.getByLabel("Расчётный счёт").fill("20208000900000000001");
      await dialog.getByLabel("МФО").fill("00014");
      await page.getByText("00014 · АКБ «Демо Банк»").click();
      await expect(dialog.getByLabel("Банк", { exact: true })).toHaveValue("АКБ «Демо Банк»");
      await screenShot(page, "company-bank-add");
      await dialog.getByRole("button", { name: "Сохранить" }).click();
      await expect(page.getByText("Основной счёт в сумах задан.")).toBeVisible();

      await spaGoto(page, "/admin/setup");
      await expect(stepCard(page, "Реквизиты для счетов").getByText("Готово")).toBeVisible();
    });
  }
});

/** Снимок экрана целиком для PR (D26G-4/6/9): только если задан E2E_SCREENSHOT_DIR. */
async function screenShot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await toastsGone(page);
  await waitForMotionEnd(page);
  await page.waitForTimeout(300);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}
