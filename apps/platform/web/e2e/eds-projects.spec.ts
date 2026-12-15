import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto, waitForMotionEnd } from "./support/app";
import { chooseOption, pickFiles } from "./support/fields";

// EDS · «Проекты: договор, акт, сканы» на MSW (D2-5): бухгалтер ведёт проект ПР-2026-104 от «Сформировать проект договора» до
// «Подписан (скан)», акт проекта ПР-2026-097 — до «Выполнено»; менеджер читает без кнопок; администратор не видит раздел;
// в интерфейсе нет слова «счёт-фактура»; axe (WCAG 2.1 AA); на 390 px договор и акт — листы на весь экран (@mobile).
// ЕД-7: действия по договору и акту — в строках «Документов проекта» в центре, а не во вкладках бокового окна.
const DOCS = { role: "region", name: "Документы проекта" } as const;
const PANEL = "#pf-context-panel";
const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;

// Скан — вымышленный: сигнатура PDF и несколько байт, без персональных данных.
const SCAN = (name: string) => ({
  name,
  mimeType: "application/pdf",
  buffer: Buffer.from("%PDF-1.4\n% demo scan, fictional\n%%EOF\n"),
});

/** Снимок без всплывающих сообщений antd: они держатся несколько секунд и закрывают шапку. */
async function settledScreenshot(page: Page, name: string): Promise<void> {
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await shot(page, name);
}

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

async function expectNoInvoiceWord(page: Page): Promise<void> {
  const text = await page.locator("body").innerText();
  expect(text).not.toMatch(/фактур/i);
}

async function openProject(page: Page, n: number): Promise<void> {
  await spaGoto(page, PR(n));
  await expect(
    page.getByRole("heading", { level: 1, name: `Проект ПР-2026-${String(n).padStart(3, "0")}` }),
  ).toBeVisible();
}

test.describe("Проекты: бухгалтер", () => {
  test.skip(({ isMobile }) => isMobile, "сценарии на десктопе; телефон — блок @mobile");

  test("список → договор от проекта до «Подписан» → акт → «Выполнено»", async ({ page }) => {
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, "/eds/projects");
    await expect(page.getByRole("heading", { level: 1, name: /Проекты/ })).toBeVisible();
    const table = page.getByRole("table");
    await expect(table.getByText("ПР-2026-104")).toBeVisible();
    await expect(table.getByText("ПР-2026-097")).toBeVisible();
    await settledScreenshot(page, "projects-list");
    await expectNoViolations(page, "список проектов");
    await expectNoInvoiceWord(page);

    // фильтр «С проблемами»: проект без договора
    await page.getByRole("checkbox", { name: "С проблемами" }).click();
    await expect(table.getByText("ПР-2026-097")).toHaveCount(0);
    await expect(table.getByText("ПР-2026-104")).toBeVisible();
    await page.getByRole("checkbox", { name: "С проблемами" }).click();
    await expect(table.getByText("ПР-2026-097")).toBeVisible();

    // карточка проекта без договора: «Сформировать проект договора» из принятого КП
    await openProject(page, 104);
    const created = page.getByRole(DOCS.role, { name: DOCS.name });
    await settledScreenshot(page, "contract-none");
    await expectNoViolations(page, "договор: нет проекта");
    await created.getByRole("button", { name: "Сформировать проект договора по КП" }).click();

    // Х-1: договор не на визах — «На согласование клиенту» нет, причина словами; «На подпись» открывает круг виз
    const blocker = created.getByTestId("contract-send-blocker");
    await expect(blocker).toContainText("Нужны визы. Нажмите «На подпись»");
    await expect(created.getByRole("button", { name: "На согласование клиенту" })).toHaveCount(0);
    await settledScreenshot(page, "contract-visas-not-requested");
    await expectNoViolations(page, "договор: визы не запрошены");
    await created.getByRole("button", { name: "На подпись" }).click();
    await expect(blocker).toContainText("Нужны визы: финансы, право");
    // запрос открыт: повторное «На подпись» отказало бы, кнопки нет
    await expect(created.getByRole("button", { name: "На подпись" })).toHaveCount(0);
    await settledScreenshot(page, "contract-visas-pending");
    await expectNoViolations(page, "договор: ждёт виз бухгалтера и юриста");

    // визы собраны (проект 111): договор уходит клиенту
    await openProject(page, 111);
    const panel = page.getByRole(DOCS.role, { name: DOCS.name });
    // ДОГОВОР-ПОДПИСЬ: визы собраны — слово называет настоящий шаг, повторной «На подпись» нет
    await expect(panel.getByText(/Визы собраны\. Договор ждёт подписи/)).toBeVisible();
    await expect(panel.getByRole("button", { name: "На подпись" })).toHaveCount(0);
    await expect(panel.getByTestId("contract-send-blocker")).toHaveCount(0);
    await settledScreenshot(page, "contract-visas-done");
    await expectNoViolations(page, "договор: визы собраны, ждёт подписи");
    await panel.getByRole("button", { name: "На согласование клиенту" }).click();
    await expect(panel.getByText(/Договор у контрагента\./)).toBeVisible();
    // A2: согласие клиента — как сообщил и кто со стороны клиента
    await chooseOption(panel.getByLabel("Как клиент сообщил"), "почта");
    await panel.getByLabel("Кто со стороны клиента").fill("Каримов А., снабженец");
    await panel.getByRole("button", { name: "Отметить: согласован клиентом" }).click();
    await expect(panel.getByText(/Ждёт нашей подписи\./)).toBeVisible(); // «Отмечено сотрудником» — в «Истории»
    await settledScreenshot(page, "contract-issued");
    await expectNoViolations(page, "договор: ожидает подписания");

    // КОНТРАКТ-РОЛИ: пока нашей подписи нет, отметки «подписан» нет; подписал уполномоченный в EDS — отметка появилась
    await expect(panel.getByRole("button", { name: "Отметить: подписан" })).toHaveCount(0);
    const signed = await page.evaluate(() =>
      fetch("/api/v1/eds/projects/111/mock/signing-step", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ visas: "signed" }),
      }).then((r) => r.status),
    );
    expect(signed).toBe(200);
    await page.waitForTimeout(5_500); // кеш карточки живёт `staleTime` клиента
    await spaGoto(page, "/eds/projects");
    await expect(page.getByRole("heading", { level: 1, name: /Проекты/ })).toBeVisible();
    await openProject(page, 111);

    // OBL-PAPER-FIX: одна форма — окно «Внести подписанный оригинал»; второй формы со сканом на странице нет
    await expect(panel.getByRole("button", { name: "Отметить: подписан" })).toHaveCount(0);
    await panel.getByRole("button", { name: "Внести подписанный оригинал" }).click();
    const form = page.getByRole("dialog", { name: "Подписанный оригинал" });
    await expect(form.getByRole("button", { name: "Внести" })).toBeDisabled();
    await form.getByRole("combobox").click();
    await page.getByTitle(/Демо Директоров/).click();
    await form.getByLabel("Дата подписания").fill("01.12.2026");
    await form.getByLabel("Дата подписания").press("Enter");
    await form.locator('input[type="file"]').setInputFiles(SCAN("dogovor-demo.pdf"));
    await form.getByRole("button", { name: "Внести" }).click();
    await expect(form).toBeHidden();
    await expect(panel.getByText("Подписан", { exact: true }).first()).toBeVisible();
    await settledScreenshot(page, "contract-signed");
    await expectNoViolations(page, "договор подписан");
    await expectNoInvoiceWord(page);

    // акт: проект 097, скан подписанного акта → проект «Выполнено»
    await openProject(page, 97);
    const act = page.getByRole(DOCS.role, { name: DOCS.name });
    await expect(act.getByText(/Акт у клиента на приёмке/)).toBeVisible();
    await settledScreenshot(page, "act-issued");
    await pickFiles(act.getByLabel("Скан подписанного акта"), SCAN("akt-demo.pdf"));
    await act.getByRole("button", { name: "Прикрепить скан" }).click();
    await expect(act.getByText("Акт подписан, скан сохранён.")).toBeVisible();
    await expect(page.getByText("Проект выполнен: акт принят, все счета оплачены.")).toBeVisible();
    await settledScreenshot(page, "project-done");
    await expectNoViolations(page, "проект выполнен");
    await expectNoInvoiceWord(page);
  });

  test("СЦ-8: в шапке один статус — «Проекта договора нет», слова «Согласуйте редакцию» нет", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await openProject(page, 104);
    await expect(page.getByText("Проекта договора нет", { exact: true })).toHaveCount(1);
    await expect(page.getByText("Согласуйте редакцию договора")).toHaveCount(0);
    await expect(page.getByText("бухгалтер", { exact: false })).toHaveCount(0);
    await expect(page.getByText("Склад · Отгрузки")).toHaveCount(0);
    for (const width of [1512, 1440, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await settledScreenshot(page, `sc8-project-card-${String(width)}`);
    }
    await expectNoViolations(page, "карточка проекта: один статус в шапке");
  });

  test("ЕД-7: «Сведения» и «История» в окне, документы и действия — в центре", async ({ page }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openProject(page, 97);
    const side = page.locator(PANEL);
    await expect(side.getByRole("tab")).toHaveText(["Сведения", "История"]);
    await expect(side.getByText("Клиент", { exact: true })).toBeVisible();
    await settledScreenshot(page, "project-card-facts");
    await expectNoViolations(page, "карточка проекта: сведения");
    await side.getByRole("tab", { name: "История" }).click();
    await side.getByRole("button", { name: "Акт" }).click();
    await expect(side.getByRole("button", { name: "Акт" })).toHaveAttribute("aria-pressed", "true");
    await settledScreenshot(page, "project-card-history");
    await expectNoViolations(page, "карточка проекта: история");
  });

  test("счёт оплачен, товар не доставлен: «Акт — после доставки», кнопки нет (СЦ-9)", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openProject(page, 98);
    const act = page.getByRole(DOCS.role, { name: DOCS.name });
    await expect(act.getByText(/Акт — после доставки/)).toBeVisible();
    await expect(act.getByRole("button", { name: "Выпустить акт по проекту" })).toHaveCount(0);
    await settledScreenshot(page, "act-after-delivery");
    await expectNoViolations(page, "акт — после доставки");
  });

  test("акт принят клиентом в кабинете, файла нет: «Принят клиентом», без «скан» (СЦ-8)", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openProject(page, 72);
    const act = page.getByRole(DOCS.role, { name: DOCS.name });
    await expect(act.getByText("Клиент принял акт в кабинете. Скана нет.")).toBeVisible();
    await expect(act.getByText("Принят клиентом").first()).toBeVisible();
    // строка акта и его действия — без слова «скан» (у подписанного договора рядом оно есть)
    const actDetail = act
      .getByText("Клиент принял акт в кабинете. Скана нет.")
      .locator("xpath=ancestor::li[1]");
    await expect(actDetail.getByText(/скан сохранён/)).toHaveCount(0);
    await settledScreenshot(page, "act-accepted-no-scan");
    await expectNoViolations(page, "акт принят клиентом");
  });

  test("реестр «Все документы»: договор и акт проекта — вкладки и ссылка «В проекте»", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, "/eds/documents");
    await expect(page.getByRole("heading", { level: 1, name: "Все документы" })).toBeVisible();
    await page.getByRole("tab", { name: "Договоры" }).click();
    const link = page.getByRole("link", {
      name: /Открыть в проекте: Поставка насосных агрегатов/,
    });
    await expect(link).toBeVisible();
    await settledScreenshot(page, "registry-contracts");
    await expectNoViolations(page, "реестр: договоры");
    await link.click();
    await expect(page.getByRole("heading", { level: 1, name: "Проект ПР-2026-105" })).toBeVisible();
  });
});

test.describe("Проекты: чтение и доступ", () => {
  test.skip(({ isMobile }) => isMobile, "сценарии на десктопе");

  test("менеджер читает карточку, действий нет", async ({ page }) => {
    await loginAndWait(page, "engineer@demo.example");
    await openProject(page, 105);
    await expect(page.getByText("Только чтение", { exact: true })).toBeVisible();
    await expect(
      page
        .getByRole(DOCS.role, { name: DOCS.name })
        .getByRole("button", { name: /Отметить: согласован клиентом/ }),
    ).toHaveCount(0);
    await expectNoViolations(page, "менеджер: чтение");
  });

  // ПОДПИСЬ-1: «На подпись» закрыта на странице «Только чтение» и называет причину; отказ сервера показан словами.
  // Снимки для приёмки — E2E_SCREENSHOT_DIR (1512×982 и 390).
  for (const [width, height] of [
    [1512, 982],
    [390, 844],
  ] as const) {
    test(`ПОДПИСЬ-1: менеджер, «Только чтение» — «На подпись» закрыта, причина названа (${String(width)})`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "engineer@demo.example");
      await openProject(page, 105);
      const docs = page.getByRole(DOCS.role, { name: DOCS.name });
      const signing = docs.getByRole("button", { name: "На подпись" });
      await expect(signing).toBeDisabled();
      const reason = docs.locator(".pf-signing-denied").first();
      await expect(reason).toHaveAttribute("aria-label", /возможност/i);
      await reason.focus();
      await expect(page.getByRole("tooltip")).toContainText(
        "У вас нет возможности работать с договорами. Её выдают:",
      );
      await settledScreenshot(page, "project-read-only");
      await expectNoViolations(page, `менеджер: «На подпись» закрыта ${String(width)}`);
    });

    test(`ПОДПИСЬ-1: отказ 403 по «На подпись» — сообщение с причиной (${String(width)})`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      // MSW живёт в service worker — `page.route` его ответы не видит, поэтому подменяем fetch страницы
      await page.addInitScript(`(() => {
        const original = window.fetch.bind(window);
        window.fetch = (input, init) => {
          const url = input instanceof Request ? input.url : String(input);
          const method = (input instanceof Request ? input.method : init && init.method) || "GET";
          return method === "POST" && /\\/eds\\/projects\\/[^/]+\\/signing$/.test(url)
            ? Promise.resolve(new Response(
                JSON.stringify({ code: "FORBIDDEN", message: "forbidden", source: "bff" }),
                { status: 403, headers: { "content-type": "application/json" } },
              ))
            : original(input, init);
        };
      })()`);
      await loginAndWait(page, "accountant@demo.example");
      await openProject(page, 105);
      await page
        .getByRole(DOCS.role, { name: DOCS.name })
        .getByRole("button", { name: "На подпись" })
        .click();
      await expect(
        page
          .locator(".ant-message-notice")
          .getByText(/Не удалось отправить на подпись: у вас нет такой возможности\./),
      ).toBeVisible();
      await shot(page, "signing-403");
    });
  }

  // PROJ-VISIBLE: пустой список говорит правду — про скрытые тестовые компании только тем, у кого они действительно скрыты.
  // MSW живёт в service worker — `page.route` его ответы не видит: список делаем пустым, а «Показывать тестовые» — нужным
  // подменой fetch страницы.
  for (const [width, height] of [
    [1440, 900],
    [390, 844],
  ] as const) {
    for (const showTest of [false, true]) {
      test(`PROJ-VISIBLE: пустой список, «Показывать тестовые» = ${String(showTest)} (${String(width)})`, async ({
        page,
      }) => {
        await page.setViewportSize({ width, height });
        await page.addInitScript(`(() => {
          const original = window.fetch.bind(window);
          const json = (body) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
          window.fetch = async (input, init) => {
            const url = input instanceof Request ? input.url : String(input);
            if (/\\/eds\\/projects(\\?|$)/.test(url)) return json({ items: [], total: 0, offset: 0, limit: 25 });
            const response = await original(input, init);
            if (/\\/me\\/profile(\\?|$)/.test(url) && response.ok) {
              return json({ ...(await response.json()), show_test: ${String(showTest)} });
            }
            return response;
          };
        })()`);
        await loginAndWait(page, "director@demo.example");
        await spaGoto(page, "/eds/projects");
        await expect(page.getByText("Проектов пока нет")).toBeVisible();
        const hint = page.getByText(/Тестовые компании скрыты, их включают в профиле\./);
        if (showTest) await expect(hint).toHaveCount(0);
        else await expect(hint).toBeVisible();
        await expectNoViolations(
          page,
          `пустые проекты, тестовые ${String(showTest)} ${String(width)}`,
        );
        await shot(page, `projects-empty-${showTest ? "test-on" : "test-off"}`);
      });
    }
  }

  test("администратор без раздела eds.projects: «Нет доступа»", async ({ page }) => {
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/eds/projects");
    await expect(page.getByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    await expect(page.getByRole("table")).toHaveCount(0);
    await spaGoto(page, PR(104));
    await expect(page.getByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    await expectNoViolations(page, "администратор: нет доступа");
  });
});

// @mobile: проект mobile (Pixel 7, 390) гоняет только сценарии с этим тегом.
test.describe("Проекты: телефон", () => {
  test(
    "список — карточки; договор и акт — действия в строках документов, «Сведения» и «История» — в окне",
    { tag: "@mobile" },
    async ({ page, isMobile }) => {
      test.skip(!isMobile, "узкий экран — проект mobile");
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, "/eds/projects");
      await expect(page.getByRole("heading", { level: 1, name: /Проекты/ })).toBeVisible();
      await settledScreenshot(page, "mobile-projects-list");
      await expectNoViolations(page, "мобильный список проектов");

      await openProject(page, 105);
      const docs = page.getByRole(DOCS.role, { name: DOCS.name });
      await expect(docs.getByText("ДОГ-2026/105").first()).toBeVisible();
      await expect(
        docs.getByRole("button", { name: /Отметить: согласован клиентом/ }),
      ).toBeVisible();
      await settledScreenshot(page, "mobile-contract-inline");
      await expectNoViolations(page, "мобильная карточка: договор в строке");
      await expectNoInvoiceWord(page);

      // Ссылка из очереди/колокольчика ведёт на проект без `?panel=open&tab=…`: окно закрыто, кнопка шага доступна.
      await openProject(page, 104);
      await expect(page.locator(PANEL)).toBeHidden();
      const draft = page.getByRole(DOCS.role, { name: DOCS.name });
      await draft.getByRole("button", { name: "Сформировать проект договора по КП" }).click();

      // Х-1 на 390 px: договор не на визах — причина словами, «На согласование клиенту» нет; «На подпись» собирает визы
      await expect(draft.getByTestId("contract-send-blocker")).toContainText("Нужны визы");
      await expect(draft.getByRole("button", { name: "На согласование клиенту" })).toHaveCount(0);
      await draft.getByRole("button", { name: "На подпись" }).click();
      await expect(draft.getByTestId("contract-send-blocker")).toContainText(
        "Нужны визы: финансы, право",
      );
      await expect(draft.getByRole("button", { name: "На подпись" })).toHaveCount(0);
      await settledScreenshot(page, "mobile-contract-visas-pending");
      await expectNoViolations(page, "мобильная карточка: договор ждёт виз");

      await openProject(page, 97);
      await page.getByTestId("panel-toggle").click();
      await expect(page.getByRole("tab", { name: "История" })).toBeVisible();
      await settledScreenshot(page, "mobile-project-panel");
      await expectNoViolations(page, "мобильная карточка: боковое окно");

      await openProject(page, 98);
      await expect(
        page.getByRole(DOCS.role, { name: DOCS.name }).getByText(/Акт — после доставки/),
      ).toBeVisible();
      await expect(
        page
          .getByRole(DOCS.role, { name: DOCS.name })
          .getByRole("button", { name: "Выпустить акт по проекту" }),
      ).toHaveCount(0);
      await settledScreenshot(page, "act-after-delivery");
      await expectNoViolations(page, "мобильная карточка: акт после доставки");

      await openProject(page, 72);
      await expect(
        page.getByRole(DOCS.role, { name: DOCS.name }).getByText("Принят клиентом").first(),
      ).toBeVisible();
      await settledScreenshot(page, "act-accepted-no-scan");
      await expectNoViolations(page, "мобильная карточка: акт принят клиентом");
    },
  );
});
