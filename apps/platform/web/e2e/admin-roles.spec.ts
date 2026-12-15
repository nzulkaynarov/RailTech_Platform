import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import {
  loginAndWait,
  login,
  openAvatarMenu,
  railLinks,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
} from "./support/app";
import { chooseOption } from "./support/fields";

// Admin · Ролевая матрица на MSW (R-2, ADR-0012): роли — данные. Админ создаёт роль «Менеджер и бухгалтер», выдаёт её
// сотруднику, тот после входа видит ровно её модули и разделы; системные роли не редактируются; роль с сотрудниками
// не удаляется; axe; скриншоты матрицы 1440/1280/390.
const WIDTHS = [1440, 1280, 390] as const;
const PANEL = "#pf-context-panel";
const MIXED = "Менеджер и бухгалтер";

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

async function openRoles(page: Page): Promise<void> {
  await spaGoto(page, "/admin/roles");
  await expect(page.getByRole("heading", { level: 1, name: "Роли и права" })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Администратор/ })).toBeVisible();
}

function matrix(page: Page) {
  return page.locator("table.pf-matrix");
}

async function signOut(page: Page): Promise<void> {
  await openAvatarMenu(page);
  await page.getByRole("menuitem", { name: "Выйти" }).click();
  await expect(page).toHaveURL(/\/login/);
}

test.describe("Ролевая матрица: роли — данные", () => {
  test.skip(({ isMobile }) => isMobile, "сценарий на десктопе; ширины проверяет блок axe");

  test("админ создаёт «Менеджер и бухгалтер», выдаёт сотруднику — тот видит ровно эти модули и разделы", async ({
    page,
  }) => {
    await loginAndWait(page, "admin@demo.example");
    await openRoles(page);

    // Системные роли — только чтение: замок, подпись, ни одного поля выбора в их столбце.
    await page.getByRole("button", { name: /^Директор.*системная роль/ }).click();
    const panel = page.locator(PANEL);
    await expect(panel.getByText(/изменить или удалить её нельзя/)).toBeVisible();
    await expect(matrix(page).getByRole("combobox")).toHaveCount(0);
    await expect(panel.getByRole("button", { name: "Сохранить роль" })).toHaveCount(0);

    // Создать роль с нуля: столбец новой роли — поля выбора уровня и флажки полей. Окно поверх закрывает правый край
    // рабочей области с кнопками заголовка (подзаголовок теперь в одну строку, S2) — сначала закрыть его, как сделает человек.
    await page.getByRole("button", { name: "Скрыть боковое окно" }).click();
    await page.getByRole("button", { name: "Создать роль" }).click();
    await expect(panel.getByRole("heading", { level: 3, name: "Новая роль" })).toBeVisible();
    await panel.getByLabel("Название").fill(MIXED);
    const leads = matrix(page).getByRole("combobox", {
      name: `Лиды, Ждут ответа, База знаний — роль «${MIXED}»`,
    });
    await chooseOption(leads, "Полный доступ");
    const payments = matrix(page).getByRole("combobox", {
      name: `Финансы · подтвердить оплату, запросить платёжку — роль «${MIXED}»`,
    });
    await chooseOption(payments, "Полный доступ");
    await settledScreenshot(page, "roles-new");
    await panel.getByRole("button", { name: "Создать роль" }).click();
    await expect(page.getByText(`Роль «${MIXED}» создана`)).toBeVisible();
    await expect(page.getByRole("button", { name: MIXED, exact: true })).toBeVisible();
    // Выбрана созданная роль: в её столбце — поля выбора, в окне — «Сохранить роль».
    await expect(panel.getByRole("heading", { level: 3, name: MIXED })).toBeVisible();
    await expect(leads).toBeVisible();

    // Выдать роль сотруднику в Оргструктуре.
    await spaGoto(page, "/admin/org?view=list");
    await page.getByRole("link", { name: "Открыть карточку: Демо Инженеров" }).click();
    const person = page.getByTestId("cap-page");
    await expect(person.getByRole("heading", { level: 1, name: "Демо Инженеров" })).toBeVisible();
    // Роли у человека больше не выдаются галочками на карточке (ACCESS-PERSON-PAGE): набор выдаёт прямой вызов BFF, как приглашение.
    const granted = await page.evaluate<number>(`(async () => {
      const csrf = decodeURIComponent(/(?:^|; )rt_pf_csrf=([^;]*)/.exec(document.cookie)?.[1] ?? "");
      const headers = { "Content-Type": "application/json", "X-CSRF-Token": csrf };
      const roles = await (await fetch("/api/v1/admin/roles", { headers })).json();
      const role = roles.items.find((r) => r.name === ${JSON.stringify(MIXED)});
      const response = await fetch("/api/v1/admin/users/u-demo-engineer", {
        method: "PATCH",
        headers,
        body: JSON.stringify({ role_ids: [role.id] }),
      });
      return response.status;
    })()`);
    expect(granted).toBe(200);
    await page.reload();
    await spaGoto(page, "/admin/org?view=list");
    await expect(page.getByRole("row", { name: /Демо Инженеров/ })).toContainText(MIXED);

    // Сотрудник входит: рейл и подменю — ровно разделы роли, Dashboard нет — первый раздел роли.
    await signOut(page);
    await login(page, "engineer@demo.example");
    // Без «Моей очереди» вход — в первый раздел роли: после переноса почты это сам список лидов (ЕВ-3а), не «Ждут ответа»
    await expect(page).toHaveURL(/\/crm\/leads$/);
    await expect(railLinks(page)).toHaveText(["Контакты", "Документы", "Операции"]);
    const submenu = page.getByRole("navigation", { name: "Разделы модуля" });
    await expect(submenu.getByRole("link")).toHaveText([/Лиды/, /База знаний/]);
    // «Почта» — свои письма: раздел открыт и по `crm.leads`, в меню он теперь в «Документы» (ЕВ-3а)
    await railLinks(page).filter({ hasText: "Документы" }).click();
    await expect(submenu.getByRole("link", { name: /Почта/ })).toBeVisible();
    await railLinks(page).filter({ hasText: "Контакты" }).click();
    await settledScreenshot(page, "roles-employee-view");
    // Поиск в шапке работает и без «Моей очереди»: только по разделам роли (лиды — да, клиенты — нет).
    const search = page.getByRole("combobox", { name: "Глобальный поиск" });
    await search.click();
    await search.fill("Демо-Сервис");
    await expect(page.getByRole("option", { name: /L-2041/ })).toBeVisible();
    await expect(page.getByRole("option", { name: /ИНН 300000001/ })).toHaveCount(0);
    await search.press("Escape");
    await railLinks(page).filter({ hasText: "Документы" }).click();
    await expect(submenu.getByRole("link")).toHaveText([
      /Почта/,
      /Исходящие/,
      /Внутренние/,
      /Архив/,
    ]);
    // Название роли под аватаром — из данных.
    await expect(
      page.getByRole("button", { name: new RegExp(`${MIXED}: профиль и настройки`) }),
    ).toBeVisible();
    // Чужие разделы по прямому адресу — «Нет доступа».
    for (const path of ["/dashboard/queue", "/crm/clients", "/eds/inbox", "/admin/roles"]) {
      await spaGoto(page, path);
      await expect(page.getByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    }
    await settledScreenshot(page, "roles-employee-forbidden");

    // Роль с сотрудником удалить нельзя: понятный отказ.
    await signOut(page);
    await loginAndWait(page, "admin@demo.example");
    await openRoles(page);
    await page.getByRole("button", { name: MIXED, exact: true }).click();
    await expect(
      panel.getByText(
        "Удалить нельзя: роль выдана сотрудникам (1). Назначьте им другие роли в карточках:",
      ),
    ).toBeVisible();
    // у кого роль выдана — ссылками на карточки
    await expect(panel.getByRole("link", { name: /Демо/ })).toHaveCount(1);
    await expect(panel.getByRole("button", { name: "Удалить роль" })).toBeDisabled();
  });

  test("изменение роли: «Что произойдёт» — кто из сотрудников что получит и потеряет", async ({
    page,
  }) => {
    await loginAndWait(page, "admin@demo.example");
    await openRoles(page);
    await page.getByRole("button", { name: "Менеджер", exact: true }).click();
    const panel = page.locator(PANEL);
    await expect(panel.getByRole("heading", { level: 3, name: "Менеджер" })).toBeVisible();

    const summary = matrix(page).getByRole("combobox", {
      name: "Сводка — роль «Менеджер»",
    });
    await chooseOption(summary, "Только чтение");
    await settledScreenshot(page, "roles-edit-preview");
    await panel.getByRole("button", { name: "Сохранить роль" }).click();
    await expect(page.getByText("Роль сохранена")).toBeVisible();

    // Роль из шаблона удаляется, только если её никому не выдали: у «Менеджера» сотрудники есть.
    await expect(panel.getByRole("button", { name: "Удалить роль" })).toBeDisabled();
  });

  test("свободную роль можно удалить: подтверждение и «Что произойдёт»", async ({ page }) => {
    await loginAndWait(page, "admin@demo.example");
    await openRoles(page);
    await page.getByRole("button", { name: "Создать роль" }).click();
    const panel = page.locator(PANEL);
    await panel.getByRole("radio", { name: "Снабженец" }).check();
    await panel.getByLabel("Название").fill("Склад");
    await panel.getByRole("button", { name: "Создать роль" }).click();
    await expect(page.getByRole("button", { name: "Склад", exact: true })).toBeVisible();

    await panel.getByRole("button", { name: "Удалить роль" }).click();
    await panel.getByRole("button", { name: "Удалить", exact: true }).click();
    await expect(page.getByText("Роль удалена")).toBeVisible();
    await expect(page.getByRole("button", { name: "Склад", exact: true })).toHaveCount(0);
  });
});

test.describe("Ролевая матрица: директор — только просмотр", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам тест");

  for (const width of WIDTHS) {
    test(`директор (Admin — чтение) на ${String(width)} px: матрица для чтения, кнопок изменения нет, axe 0`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/admin/roles");
      await expect(page.getByRole("heading", { level: 1, name: "Роли и права" })).toBeVisible();
      await expect(page.getByRole("button", { name: /^Менеджер(?!-)/ })).toBeVisible();
      await expect(page.getByText("Ролевую матрицу ведёт администратор")).toHaveCount(0);
      await expect(page.getByText(/^Только просмотр/).first()).toBeVisible();
      await expect(page.getByRole("button", { name: "Создать роль" })).toHaveCount(0);
      await expect(matrix(page).getByRole("combobox")).toHaveCount(0);
      await expect(matrix(page).getByRole("checkbox")).toHaveCount(0);
      await expectNoViolations(page, `директор ${String(width)}`);
      await settledScreenshot(page, "roles-director-readonly");

      // Роль в боковом окне: описание и сотрудники, ни «Сохранить», ни «Удалить», ни «Назначить».
      await spaGoto(page, "/admin/roles?role=3&panel=open&tab=role");
      const panel = page.locator(PANEL);
      await expect(panel.getByRole("button", { name: "Сохранить роль" })).toHaveCount(0);
      await expect(panel.getByRole("button", { name: "Удалить роль" })).toHaveCount(0);
      // Вкладка «Журнал» (W13-A6): директор читает журнал роли, изменять его нечем.
      await expect(panel.getByRole("tab", { name: "Журнал" })).toHaveCount(1);
      await expectNoViolations(page, `директор, роль ${String(width)}`);
      await settledScreenshot(page, "roles-director-role");
    });
  }

  test("прямые изменения ролей у директора — 403, чтение — 200", async ({ page }) => {
    await loginAndWait(page, "director@demo.example");
    const statuses = await page.evaluate(async () => {
      const call = async (method: string, url: string, body?: unknown): Promise<number> => {
        const response = await fetch(`/api/v1${url}`, {
          method,
          headers: { "Content-Type": "application/json", "X-CSRF-Token": "x" },
          ...(body === undefined ? {} : { body: JSON.stringify(body) }),
        });
        return response.status;
      };
      return {
        list: await call("GET", "/admin/roles"),
        one: await call("GET", "/admin/roles/3"),
        create: await call("POST", "/admin/roles", {
          name: "Взлом",
          access: {},
          restricted_fields: [],
        }),
        patch: await call("PATCH", "/admin/roles/3", { name: "Взлом", version: 1 }),
        remove: await call("DELETE", "/admin/roles/3"),
        preview: await call("POST", "/admin/roles/preview", {}),
      };
    });
    expect(statuses).toEqual({
      list: 200,
      one: 200,
      create: 403,
      patch: 403,
      remove: 403,
      preview: 403,
    });
  });
});

test.describe("Ролевая матрица: ширины, axe", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам тест (390 — узкий экран)");
  for (const width of WIDTHS) {
    test(`матрица на ${String(width)} px: без горизонтальной прокрутки страницы, axe 0`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "admin@demo.example");
      await openRoles(page);
      const overflow = await page.evaluate<number>(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth",
      );
      expect(overflow).toBeLessThanOrEqual(0);
      await expectNoViolations(page, `матрица ${String(width)}`);
      await settledScreenshot(page, "roles-matrix");

      await page.getByRole("button", { name: "Создать роль" }).click();
      await expect(
        page.locator(PANEL).getByRole("heading", { level: 3, name: "Новая роль" }),
      ).toBeVisible();
      await expectNoViolations(page, `новая роль ${String(width)}`);

      await spaGoto(page, "/admin/roles?role=2&panel=open&tab=role");
      await expect(page.locator(PANEL).getByText(/изменить или удалить её нельзя/)).toBeVisible();
      await expectNoViolations(page, `системная роль ${String(width)}`);
      await settledScreenshot(page, "roles-system");
    });
  }
});
