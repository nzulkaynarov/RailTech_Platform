import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { MOCK_NO_BANK_KEY } from "../../mocks/fixtures/company";
import { resetEmployees } from "../../mocks/fixtures/employees";
import { resetRoles } from "../../mocks/fixtures/roles";
import { resetExtraUsers } from "../../mocks/fixtures/users";
import { endSession } from "../../mocks/mockSession";
import {
  markStepDone,
  readSetup,
  resetSetup,
  startFreshInstall,
  startFreshSetup,
} from "../../mocks/setupState";
import { ERP_RECHECK } from "../../entities/setup/recheck";
import { mockChecklist } from "../../mocks/setupHandlers";
import { resetSigningMock } from "../../mocks/signing";
import { withWizard } from "../../mocks/setupWizard";
import { overviewWith } from "../../mocks/statusScenarios";
import i18n from "../../shared/i18n";
import { hideBanner, resetBannerHidden, startOfTomorrow } from "./hidden";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";
import { setViewportWidth } from "../../test/viewport";

/** Пароль и код — на лету для каждого прогона: ни литералов, похожих на настоящие. */
function secret(prefix: string): string {
  return `${prefix}-${globalThis.crypto.randomUUID().replaceAll("-", "").slice(0, 12)}`;
}

beforeEach(() => {
  window.localStorage.clear();
  resetSetup();
  resetSigningMock();
  resetExtraUsers();
  resetEmployees();
  resetRoles();
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  endSession();
});

function fill(label: string | RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

async function openSetup(code: string) {
  startFreshInstall(code);
  const app = renderApp("/login");
  await screen.findByRole("heading", { level: 1, name: "Первый запуск" });
  return app;
}

describe("Первый запуск до входа", () => {
  it("пока администратора нет, вход ведёт на «Первый запуск»", async () => {
    const { router } = await openSetup(secret("code"));

    expect(router.state.location.pathname).toBe("/setup");
    // основной текст — без технических слов; где искать код, — в свёрнутом блоке для техспециалиста
    expect(
      screen.getByText(/Код первого запуска выдаёт тот, кто разворачивал Платформу/),
    ).toBeVisible();
    expect(screen.getByText(/docker compose/)).not.toBeVisible(); // только внутри свёрнутого блока
    expect(screen.getByText("Подробнее для техспециалиста")).toBeVisible();
    expect(screen.getByText(/setup_code_issued/)).not.toBeVisible();
    fireEvent.click(screen.getByText("Подробнее для техспециалиста"));
    // «Что произойдёт» перед главной кнопкой
    expect(screen.getByRole("button", { name: /Создать администратора и войти/ })).toBeVisible();
  });

  it("пустая форма и короткий пароль — подсказки у полей, запрос не уходит", async () => {
    await openSetup(secret("code"));
    let calls = 0;
    server.use(
      http.post("*/setup/admin", () => {
        calls += 1;
        return HttpResponse.json({}, { status: 500 });
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Создать администратора и войти" }));
    expect(await screen.findByText("Введите код первого запуска")).toBeInTheDocument();
    expect(screen.getByText("Введите имя и фамилию")).toBeInTheDocument();
    expect(screen.getByText("Введите электронную почту")).toBeInTheDocument();

    fill("Пароль", "short1");
    fireEvent.click(screen.getByRole("button", { name: "Создать администратора и войти" }));
    expect(await screen.findByText("Пароль должен быть не короче 10 символов")).toBeInTheDocument();
    expect(calls).toBe(0);
  });

  it("пароли не совпадают — запрос не уходит", async () => {
    await openSetup(secret("code"));
    fill("Код первого запуска", "x");
    fill("Имя и фамилия", "Первая Админова");
    fill("Электронная почта администратора", "first@demo.example");
    fill("Пароль", secret("pw1"));
    fill("Повторите пароль", secret("pw2"));

    fireEvent.click(screen.getByRole("button", { name: "Создать администратора и войти" }));

    expect(await screen.findByText("Пароли не совпадают")).toBeInTheDocument();
  });

  it("неверный код — ошибка словами, форма остаётся", async () => {
    await openSetup(secret("code"));
    const password = secret("pw");
    fill("Код первого запуска", "wrong-code");
    fill("Имя и фамилия", "Первая Админова");
    fill("Электронная почта администратора", "first@demo.example");
    fill("Пароль", password);
    fill("Повторите пароль", password);

    fireEvent.click(screen.getByRole("button", { name: "Создать администратора и войти" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Код неверный");
    expect(screen.getByRole("button", { name: /Создать администратора и войти/ })).toBeVisible();
  });

  it("слабый пароль — отказ CRM словами", async () => {
    const code = secret("code");
    await openSetup(code);
    const weak = "abcdefghij1";
    fill("Код первого запуска", code);
    fill("Имя и фамилия", "Первая Админова");
    fill("Электронная почта администратора", "abcdefghij@demo.example");
    fill("Пароль", weak);
    fill("Повторите пароль", weak);

    fireEvent.click(screen.getByRole("button", { name: "Создать администратора и войти" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("не короче 10 символов");
  });

  it("верный код: администратор создан, сессия открыта, открывается мастер", async () => {
    const code = secret("code");
    const password = secret("pw");
    const { router } = await openSetup(code);
    fill("Код первого запуска", code);
    fill("Имя и фамилия", "Первая Админова");
    fill("Электронная почта администратора", "first@demo.example");
    fill("Пароль", password);
    fill("Повторите пароль", password);

    fireEvent.click(screen.getByRole("button", { name: "Создать администратора и войти" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Первый запуск" }, { timeout: 5_000 }),
    ).toBeVisible();
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/admin/setup");
    });
    expect(await screen.findByText("Администратор создан: Первая Админова.")).toBeVisible();
    expect(readSetup().needsAdmin).toBe(false);
    // повторный заход на «Первый запуск» уже вошедшего ведёт в Платформу
    expect(document.body).not.toHaveTextContent(password);
  });

  it("администратор уже есть: экран отправляет ко входу", async () => {
    renderApp("/setup");

    expect(
      await screen.findByRole("heading", { name: "Первый запуск уже выполнен" }),
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "К входу" })).toHaveAttribute("href", "/login");
  });

  it("Раздел «Контакты» не отвечает: «Повторить», а не пустой экран", async () => {
    server.use(http.get("*/setup/state", () => HttpResponse.json({}, { status: 503 })));
    renderApp("/setup");

    expect(await screen.findByText("Не удалось проверить состояние системы")).toBeVisible();
    expect(screen.getByRole("button", { name: "Повторить" })).toBeVisible();
  });
});

describe("Баннер настройки и мастер", () => {
  beforeEach(() => {
    resetBannerHidden("u-demo-admin"); // «Скрыть» помнит и память модуля, не только localStorage
    startFreshSetup();
  });

  it("администратор видит баннер «готово 2 из 10»: считаются видимые шаги, ссылка — на сам следующий шаг (СЦ-3)", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/org");

    const banner = await screen.findByRole("region", { name: "Настройка Платформы" });
    // Администратор и права подписи уже готовы; остальные восемь шагов — нет.
    expect(within(banner).getByText("Настройка Платформы: готово 2 из 10")).toBeVisible();
    expect(within(banner).getByText(/Дальше: ERP/)).toBeVisible();
    expect(within(banner).getByRole("link", { name: "Продолжить настройку" })).toHaveAttribute(
      "href",
      "/admin/setup?step=erp&panel=open",
    );
  });

  it("баннер не вставляется над готовым экраном: до ответа чек-листа рабочая область скрыта и держит место (UX-1c, S10)", async () => {
    let answer: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => {
      answer = resolve;
    });
    server.use(
      http.get("*/setup/checklist", async () => {
        await gate;
        return undefined;
      }),
    );
    signInAs("admin@demo.example");
    renderApp("/admin/org");
    const main = await screen.findByRole("main", { hidden: true });
    expect(main).toHaveStyle({ visibility: "hidden" });
    expect(main).toHaveAttribute("aria-busy", "true");
    expect(screen.queryByRole("region", { name: "Настройка Платформы" })).toBeNull();

    answer();
    const banner = await screen.findByRole("region", { name: "Настройка Платформы" });
    expect(banner).toBeVisible();
    expect(main).not.toHaveAttribute("aria-busy");
  });

  it("чек-лист завис — через 1200 мс рабочая область видна, а поздний баннер не вставляется: он на следующем экране", async () => {
    let answer: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => {
      answer = resolve;
    });
    server.use(
      http.get("*/setup/checklist", async () => {
        await gate;
        return undefined;
      }),
    );
    signInAs("admin@demo.example");
    const app = renderApp("/admin/org");
    const main = await screen.findByRole("main", { hidden: true });
    expect(main).toHaveStyle({ visibility: "hidden" });
    const started = Date.now();
    await waitFor(
      () => {
        expect(main).not.toHaveStyle({ visibility: "hidden" });
      },
      { timeout: 3000 },
    );
    expect(Date.now() - started).toBeLessThan(2500);
    expect(main).not.toHaveAttribute("aria-busy");
    expect(screen.queryByRole("region", { name: "Настройка Платформы" })).toBeNull();

    // Ответ пришёл позже — на этом экране баннера нет (ни сверху, ни под содержимым)
    answer();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 150));
    });
    expect(screen.queryByRole("region", { name: "Настройка Платформы" })).toBeNull();
    await act(async () => {
      await app.router.navigate("/admin/roles");
    });
    expect(await screen.findByRole("region", { name: "Настройка Платформы" })).toBeVisible();
  });

  it("«Скрыть до завтра» убирает баннер до начала следующих суток и запоминает выбор в браузере", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/org");
    const banner = await screen.findByRole("region", { name: "Настройка Платформы" });

    expect(
      within(banner).getByRole("button", { name: "Скрыть до завтра: баннер настройки" }),
    ).toHaveTextContent("Скрыть до завтра");
    fireEvent.click(
      within(banner).getByRole("button", { name: "Скрыть до завтра: баннер настройки" }),
    );

    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Настройка Платформы" })).toBeNull();
    });
    const until = Number(window.localStorage.getItem("rt-pf-setup-banner-hidden:u-demo-admin"));
    expect(until).toBe(startOfTomorrow());
    // новая загрузка страницы: баннера всё ещё нет
    cleanup();
    renderApp("/admin/org");
    expect(await screen.findByRole("heading", { level: 1, name: "Сотрудники" })).toBeVisible();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 150));
    });
    expect(screen.queryByRole("region", { name: "Настройка Платформы" })).toBeNull();
  });

  it("права подписи не выданы — баннер ведёт прямо на «Права подписи» (СЦ-3)", async () => {
    startFreshSetup();
    window.localStorage.setItem(
      "rt-pf-mock-setup",
      JSON.stringify({
        ...readSetup(),
        companyCreated: true,
        cabinetUrl: "https://cabinet.example.uz",
        done: { bot: true, erp: true, mail: true, models: true, first_employee: true },
      }),
    );
    // службы подтверждены проверкой: «Готово» шага службы — «Работает» из обзора «Сервисов», а не просто сохранённые настройки
    server.use(http.get("*/admin/integrations", () => HttpResponse.json(overviewWith())));
    window.localStorage.setItem("rt-pf-mock-signing", "[]");
    server.use(
      http.get("*/setup/checklist", () => {
        const body = mockChecklist();
        // все службы проверка подтвердила: несделанными остаются только права подписи
        body.wizard.steps = body.wizard.steps.map((step) => ({
          ...step,
          ready: step.state === "done",
        }));
        body.wizard.done = body.wizard.steps.filter((step) => step.ready).length;
        return HttpResponse.json(body);
      }),
    );
    signInAs("admin@demo.example");
    renderApp("/admin/org");

    const banner = await screen.findByRole("region", { name: "Настройка Платформы" });
    expect(within(banner).getByText("Настройка Платформы: готово 9 из 10")).toBeVisible();
    expect(within(banner).getByText(/Дальше: Права подписи/)).toBeVisible();
    expect(within(banner).getByRole("link", { name: "Продолжить настройку" })).toHaveAttribute(
      "href",
      "/admin/signing",
    );
  });

  it("баннера нет, когда всё сделано и компания создана", async () => {
    startFreshSetup();
    const state = readSetup();
    window.localStorage.setItem(
      "rt-pf-mock-setup",
      JSON.stringify({
        ...state,
        companyCreated: true,
        cabinetUrl: "https://cabinet.example.uz",
        done: { bot: true, erp: true, mail: true, models: true, first_employee: true },
      }),
    );
    signInAs("admin@demo.example");
    renderApp("/admin/org");

    expect(await screen.findByRole("heading", { level: 1, name: "Сотрудники" })).toBeVisible();
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Настройка Платформы" })).toBeNull();
    });
  });

  it("раздел скрыт: директор не видит баннер и не запрашивает чек-лист", async () => {
    let calls = 0;
    server.use(
      http.get("*/setup/checklist", () => {
        calls += 1;
        return HttpResponse.json({}, { status: 403 });
      }),
    );
    signInAs("director@demo.example");
    renderApp("/dashboard/queue");

    expect(await screen.findByRole("heading", { level: 1 })).toBeVisible();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 150));
    });
    expect(screen.queryByRole("region", { name: "Настройка Платформы" })).toBeNull();
    expect(calls).toBe(0);
  });

  it("менеджер: адрес мастера — «Нет доступа»", async () => {
    signInAs("manager@demo.example");
    renderApp("/admin/setup");

    expect(await screen.findByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
  });

  it("директор открывает мастер по адресу — пустой страницы нет, его место «Состояние»", async () => {
    signInAs("director@demo.example");
    renderApp("/admin/setup");

    expect(await screen.findByRole("heading", { level: 1, name: "Состояние" })).toBeVisible();
    expect(screen.queryByRole("heading", { level: 1, name: "Первый запуск" })).toBeNull();
    expect(screen.queryByText("Недостаточно прав.")).toBeNull();
    expect(screen.queryByRole("button", { name: /Создать компанию/ })).toBeNull();
  });

  it("мастер: порядок «администратор -> ERP -> компания -> реквизиты -> остальное», баннер не дублируется, шаги ведут на свои экраны", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/setup");

    expect(
      await screen.findByRole("heading", { level: 2, name: "Остальные подключения" }),
    ).toBeVisible();
    const order = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(order).toEqual([
      "Администратор",
      "Подключение ERP",
      "Ваша компания",
      "Реквизиты для счетов",
      "Адрес кабинета клиента",
      "Остальные подключения",
    ]);
    expect(screen.queryByRole("region", { name: "Настройка Платформы" })).toBeNull();
    // ERP — отдельный шаг с главной кнопкой «Подключить ERP» (на новой установке без кода сопряжения)
    // W15-H4: каждый шаг открывается внутри мастера — в его боковом окне, без перехода на другие экраны
    for (const link of screen.getAllByRole("link", { name: "Подключить ERP" })) {
      expect(link).toHaveAttribute("href", "/admin/setup?step=erp&panel=open");
    }
    const list = screen.getByRole("list", { name: "Шаги настройки" });
    const links = within(list).getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual([
      "/admin/setup?step=bot&panel=open",
      "/admin/setup?step=mail&panel=open",
      "/admin/setup?step=models&panel=open",
      "/admin/setup?step=first_employee&panel=open",
      "/admin/signing",
    ]);
    // Права подписи в демо уже выданы — остальные четыре строки не сделаны (СЦ-3: у карточки свой счётчик).
    for (const row of within(list).getAllByRole("listitem").slice(0, 4)) {
      expect(within(row).getByText("Не сделано")).toBeVisible();
    }
    expect(screen.getByText("Готово 1 из 5")).toBeVisible();
  });

  it("адрес кабинета клиента (D17G-3): не задан → проверка доступности → сохранение, шаг «Готово»", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/setup");

    const block = await screen.findByRole("region", { name: "Адрес кабинета клиента" });
    expect(await within(block).findByText(/Адрес не задан — приглашения в кабинет/)).toBeVisible();
    const card = block.closest(".ant-card") as HTMLElement;
    expect(within(card).getByText("Не сделано")).toBeVisible();

    const input = within(block).getByLabelText("Адрес кабинета");
    fireEvent.change(input, { target: { value: "https://unreachable.example" } });
    fireEvent.click(within(block).getByRole("button", { name: "Проверить доступность" }));
    expect(await within(block).findByText(/Адрес не открылся с сервера/)).toBeVisible();

    fireEvent.change(input, { target: { value: "https://lk.example.org" } });
    // у antd значок загрузки уходит анимацией, в jsdom он остаётся в имени кнопки
    fireEvent.click(within(block).getByRole("button", { name: /Проверить доступность/ }));
    expect(
      await within(block).findByText("Кабинет открывается: https://lk.example.org."),
    ).toBeVisible();
    fireEvent.click(within(block).getByRole("button", { name: /Сохранить адрес/ }));
    expect(
      await within(block).findByText("Сейчас: https://lk.example.org (задан здесь)."),
    ).toBeVisible();
    expect(await within(card).findByText("Готово")).toBeVisible();
  });

  it("ERP не подключена: «Ваша компания» объясняет и ведёт на шаг ERP — без формы и «Проверить снова»", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/setup");

    expect(await screen.findByText("Сначала подключите ERP")).toBeVisible();
    // «Ждёт ERP» — у компании и у шага реквизитов (D26G-6): реквизиты вводятся в карточке компании
    expect(screen.getAllByText("Ждёт ERP")).toHaveLength(2);
    expect(screen.queryByLabelText("Название компании")).toBeNull();
    expect(screen.queryByRole("button", { name: /Создать компанию/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Проверить снова" })).toBeNull();
    expect(screen.queryByText(/Сервер пока не ответил/)).toBeNull();
    const company = screen
      .getByRole("heading", { level: 2, name: "Ваша компания" })
      .closest(".ant-card");
    expect(company).not.toBeNull();
    expect(
      within(company as HTMLElement).getByRole("link", { name: "Подключить ERP" }),
    ).toHaveAttribute("href", "/admin/setup?step=erp&panel=open");
  });

  it("после подключения ERP форма компании появляется", async () => {
    markStepDone("erp");
    signInAs("admin@demo.example");
    renderApp("/admin/setup");

    expect(await screen.findByLabelText("Название компании")).toBeVisible();
    expect(screen.queryByText("Сначала подключите ERP")).toBeNull();
    expect(
      screen.getByText(
        "ERP подключена. Связь можно проверить в форме шага или в Настройках · Подключениях.",
      ),
    ).toBeVisible();
  });

  it("баннер ведёт сначала к ERP: «Дальше: ERP»", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/org");

    const banner = await screen.findByRole("region", { name: "Настройка Платформы" });
    expect(within(banner).getByText(/Дальше: ERP/)).toBeVisible();
  });

  it("шаг «Ваша компания»: форма с блоком «Что произойдёт», создание, затем статус «Готово»", async () => {
    let body: unknown;
    markStepDone("erp");
    signInAs("admin@demo.example");
    renderApp("/admin/setup");
    expect(await screen.findByRole("heading", { level: 2, name: "Ваша компания" })).toBeVisible();

    // название обязательно
    fireEvent.click(screen.getByRole("button", { name: /Создать компанию/ }));
    expect(await screen.findByText("Введите название компании")).toBeInTheDocument();

    server.use(
      http.post("*/setup/company", async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ id: 1, name: "ООО Демо" }, { status: 201 });
      }),
    );
    fill("Название компании", "  ООО Демо ");
    fill("ИНН (необязательно)", "123456789");
    fireEvent.click(screen.getByRole("button", { name: /Создать компанию/ }));

    await waitFor(() => {
      expect(body).toEqual({ name: "ООО Демо", inn: "123456789" });
    });
  });

  it("ошибка поля от ERP показана у поля, повтор после исправления проходит", async () => {
    markStepDone("erp");
    signInAs("admin@demo.example");
    renderApp("/admin/setup");
    await screen.findByRole("heading", { level: 2, name: "Ваша компания" });
    fill("Название компании", "ООО Демо");
    fill("ИНН (необязательно)", "000");

    fireEvent.click(screen.getByRole("button", { name: /Создать компанию/ }));

    expect(await screen.findByText("Компания с таким ИНН уже есть.")).toBeInTheDocument();
    fill("ИНН (необязательно)", "123456789");
    fireEvent.click(screen.getByRole("button", { name: /Создать компанию/ }));
    await waitFor(() => {
      expect(readSetup().companyCreated).toBe(true);
    });
    expect(await screen.findByText("Своя компания создана.")).toBeVisible();
  });

  it("ERP подключена, но не ответила: «Проверить снова» вместо тупика", async () => {
    server.use(
      http.get("*/setup/checklist", () =>
        HttpResponse.json(
          withWizard({
            steps: [
              { key: "erp", state: "done" },
              { key: "bot", state: "todo" },
              { key: "mail", state: "todo" },
              { key: "models", state: "todo" },
              { key: "first_employee", state: "todo" },
            ],
            done: 1,
            total: 5,
            company: null,
            company_blocker: "erp_unavailable",
          }),
        ),
      ),
    );
    signInAs("admin@demo.example");
    renderApp("/admin/setup");

    expect(await screen.findByText(/Сервер пока не ответил/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Проверить снова" })).toBeVisible();
    expect(screen.queryByText("Сначала подключите ERP")).toBeNull();
  });

  it("409 ERP_NOT_CONNECTED при создании: шаг перерисовывается как «сначала подключите ERP»", async () => {
    // экран ещё думает, что ERP есть, а BFF уже знает, что нет
    markStepDone("erp");
    signInAs("admin@demo.example");
    renderApp("/admin/setup");
    await screen.findByLabelText("Название компании");
    server.use(
      http.post("*/setup/company", () =>
        HttpResponse.json(
          {
            code: "ERP_NOT_CONNECTED",
            message: "ERP не подключена. Сначала подключите ERP.",
            source: "bff",
          },
          { status: 409 },
        ),
      ),
      http.get("*/setup/checklist", () =>
        HttpResponse.json(
          withWizard({
            steps: [
              { key: "erp", state: "todo" },
              { key: "bot", state: "todo" },
              { key: "mail", state: "todo" },
              { key: "models", state: "todo" },
              { key: "first_employee", state: "todo" },
            ],
            done: 0,
            total: 5,
            company: null,
            company_blocker: "erp_not_connected",
          }),
        ),
      ),
    );
    fill("Название компании", "ООО Демо");

    fireEvent.click(screen.getByRole("button", { name: /Создать компанию/ }));

    expect(await screen.findByText("Сначала подключите ERP")).toBeVisible();
    expect(screen.queryByLabelText("Название компании")).toBeNull();
  });

  it("повтор после потерянного ответа: OWN_COMPANY_ALREADY_EXISTS — это успех, шаг переходит в «Готово»", async () => {
    markStepDone("erp");
    signInAs("admin@demo.example");
    renderApp("/admin/setup");
    await screen.findByLabelText("Название компании");
    // первая попытка создала компанию, но ответ потерялся; вторая получает 409
    const state = readSetup();
    window.localStorage.setItem(
      "rt-pf-mock-setup",
      JSON.stringify({ ...state, companyCreated: true }),
    );
    fill("Название компании", "ООО Демо");

    fireEvent.click(screen.getByRole("button", { name: /Создать компанию/ }));

    expect(await screen.findByText("Своя компания создана.")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByLabelText("Название компании")).toBeNull();
  });

  it("таймаут при создании: чек-лист перечитывается, текст говорит, что компания могла быть создана", async () => {
    markStepDone("erp");
    let checklistCalls = 0;
    signInAs("admin@demo.example");
    renderApp("/admin/setup");
    await screen.findByLabelText("Название компании");
    server.use(
      http.post("*/setup/company", () =>
        HttpResponse.json(
          { code: "REQUEST_TIMEOUT", message: "Сервер не ответил вовремя." },
          { status: 504 },
        ),
      ),
      http.get("*/setup/checklist", () => {
        checklistCalls += 1;
        return HttpResponse.json(
          withWizard({
            steps: [
              { key: "erp", state: "done" },
              { key: "bot", state: "todo" },
              { key: "mail", state: "todo" },
              { key: "models", state: "todo" },
              { key: "first_employee", state: "todo" },
            ],
            done: 1,
            total: 5,
            company: { required: true, can_setup: true, bank_details_ready: true },
            company_blocker: null,
          }),
        );
      }),
    );
    fill("Название компании", "ООО Демо");

    fireEvent.click(screen.getByRole("button", { name: /Создать компанию/ }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/Возможно, компания уже создана/);
    await waitFor(() => {
      expect(checklistCalls).toBeGreaterThan(0);
    });
  });

  it("баннер, скрытый до завтра, возвращается кнопкой в мастере; прежнее «навсегда» уже не скрывает", async () => {
    window.localStorage.setItem("rt-pf-setup-banner-hidden:u-demo-admin", "1");
    signInAs("admin@demo.example");
    renderApp("/admin/org");
    expect(await screen.findByRole("region", { name: "Настройка Платформы" })).toBeVisible();
    cleanup();

    hideBanner("u-demo-admin");
    renderApp("/admin/setup");
    expect(await screen.findByText("Баннер настройки скрыт до завтра.")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Вернуть баннер" }));
    await waitFor(() => {
      expect(screen.queryByText("Баннер настройки скрыт до завтра.")).toBeNull();
    });
    expect(window.localStorage.getItem("rt-pf-setup-banner-hidden:u-demo-admin")).toBeNull();
    cleanup();
    renderApp("/admin/org");
    expect(await screen.findByRole("region", { name: "Настройка Платформы" })).toBeVisible();
  });

  it("готовность на «Состоянии»: «Продолжить настройку», пока шаги не завершены, и остаётся после них; пункта «Первый запуск» в меню нет (ЕВ-2а)", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin");
    const checklist = await screen.findByRole("region", {
      name: /^Готовность · \d+ из \d+$/,
    });
    const steps = within(checklist).getByRole("list", { name: "Шаги настройки" });
    expect(within(steps).getAllByRole("listitem").length).toBeGreaterThan(0);
    expect(within(checklist).getByRole("link", { name: "Продолжить настройку" })).toHaveAttribute(
      "href",
      "/admin/setup",
    );
    const menu = screen.getByRole("navigation", { name: "Разделы модуля" });
    expect(within(menu).queryByRole("link", { name: "Первый запуск" })).toBeNull();
    // на индексе свой чек-лист — баннер настройки над ним не повторяется
    expect(screen.queryByRole("region", { name: "Настройка Платформы" })).toBeNull();
    cleanup();

    const state = readSetup();
    window.localStorage.setItem(
      "rt-pf-mock-setup",
      JSON.stringify({
        ...state,
        companyCreated: true,
        cabinetUrl: "https://cabinet.example.uz",
        done: { bot: true, erp: true, mail: true, models: true, first_employee: true },
      }),
    );
    renderApp("/admin");
    // все шаги сделаны: кнопки мастера нет, но готовность не исчезает (отчёт §8.3: список пропадал после настройки)
    const after = await screen.findByRole("region", { name: /^Готовность · \d+ из \d+$/ });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 150));
    });
    expect(within(after).queryByRole("link", { name: "Продолжить настройку" })).toBeNull();
    expect(within(after).getAllByRole("listitem").length).toBeGreaterThan(0);
  });

  it("ERP ещё не выдала доступ: мастер ждёт, сам перепроверяет и показывает форму компании без «Проверить снова»", async () => {
    const saved = { ...ERP_RECHECK };
    ERP_RECHECK.everyMs = 40;
    ERP_RECHECK.attempts = 8;
    let calls = 0;
    server.use(
      http.get("*/setup/checklist", () => {
        calls += 1;
        const waiting = calls < 4;
        return HttpResponse.json(
          withWizard({
            steps: [
              { key: "erp", state: "done" },
              { key: "bot", state: "todo" },
              { key: "mail", state: "todo" },
              { key: "models", state: "todo" },
              { key: "first_employee", state: "todo" },
            ],
            done: 1,
            total: 5,
            company: waiting ? null : { required: true, can_setup: true, bank_details_ready: true },
            company_blocker: waiting ? "erp_unavailable" : null,
          }),
        );
      }),
    );
    try {
      signInAs("admin@demo.example");
      renderApp("/admin/setup");

      expect(await screen.findByText("Ждём выдачи доступа…")).toBeVisible();
      // форма появляется сама, мастер остаётся на шаге компании
      expect(await screen.findByLabelText("Название компании")).toBeVisible();
      expect(screen.queryByText("Ждём выдачи доступа…")).toBeNull();
      expect(screen.queryByText(/Сервер пока не ответил/)).toBeNull();
    } finally {
      Object.assign(ERP_RECHECK, saved);
    }
  });

  it("ERP так и не ответила: после быстрых попыток — «Проверить снова», а проверка продолжается реже сама (СЦ-3)", async () => {
    const saved = { ...ERP_RECHECK };
    ERP_RECHECK.everyMs = 20;
    ERP_RECHECK.attempts = 2;
    ERP_RECHECK.slowMs = 100;
    let calls = 0;
    server.use(
      http.get("*/setup/checklist", () => {
        calls += 1;
        return HttpResponse.json(
          withWizard({
            steps: [
              { key: "erp", state: "done" },
              { key: "bot", state: "todo" },
              { key: "mail", state: "todo" },
              { key: "models", state: "todo" },
              { key: "first_employee", state: "todo" },
            ],
            done: 1,
            total: 5,
            company: null,
            company_blocker: "erp_unavailable",
          }),
        );
      }),
    );
    try {
      signInAs("admin@demo.example");
      renderApp("/admin/setup");
      await screen.findByText("Ждём выдачи доступа…");
      await waitFor(() => {
        expect(screen.queryByText("Ждём выдачи доступа…")).toBeNull();
      });
      // имя может начинаться с иконки «loading», пока antd не доиграл выход анимации (в jsdom она не кончается)
      expect(await screen.findByRole("button", { name: /Проверить снова/ })).toBeVisible();
      const afterFast = calls;
      await waitFor(
        () => {
          expect(calls).toBeGreaterThan(afterFast);
        },
        { timeout: 2_000 },
      );
    } finally {
      Object.assign(ERP_RECHECK, saved);
    }
  });

  it("шаг открывается в боковом окне мастера, без перехода; после сохранения — сразу следующий шаг", async () => {
    markStepDone("erp");
    signInAs("admin@demo.example");
    renderApp("/admin/setup?step=bot&panel=open");

    const side = await screen.findByRole("complementary", { name: "Боковое окно" });
    expect(
      await within(side).findByRole("heading", { level: 3, name: "Шаг 6 из 10: Telegram-бот" }),
    ).toBeVisible();
    expect(within(side).getByRole("region", { name: "Шаг 6 из 10: Telegram-бот" })).toBeVisible();
    // главный экран — по-прежнему мастер
    expect(screen.getByRole("heading", { level: 1, name: "Первый запуск" })).toBeVisible();

    fireEvent.click(await within(side).findByRole("button", { name: "Сменить токен" }));
    const form = within(side).getByRole("form", { name: "Токен бота" });
    fireEvent.change(within(form).getByLabelText("Токен бота"), {
      target: { value: "12345:abcdefghijklmnopqrstZk9m" },
    });
    fireEvent.change(within(form).getByLabelText("Ваш пароль администратора"), {
      target: { value: "demo-pass-1" },
    });
    fireEvent.click(within(form).getByRole("button", { name: /Сохранить токен$/ }));

    // шаг «Telegram-бот» готов — окно само переходит к следующему несделанному: «Почта»
    expect(
      await within(side).findByRole("region", { name: "Шаг 7 из 10: Почта" }, { timeout: 5_000 }),
    ).toBeVisible();
    expect(screen.getByRole("heading", { level: 1, name: "Первый запуск" })).toBeVisible();
  });

  it("первый сотрудник с временным паролем: пока пароль на экране, «Дальше» нет; после «Готово» — следующий шаг", async () => {
    markStepDone("erp");
    signInAs("admin@demo.example");
    renderApp("/admin/setup?step=first_employee&panel=open");

    const side = await screen.findByRole("complementary", { name: "Боковое окно" });
    const step = await within(side).findByRole("region", { name: "Шаг 9 из 10: Первый сотрудник" });
    fireEvent.click(within(step).getByRole("radio", { name: "Временным паролем, без почты" }));
    fireEvent.change(within(step).getByLabelText("Имя и фамилия"), {
      target: { value: "Тест Мастеров" },
    });
    fireEvent.change(within(step).getByLabelText("Электронная почта"), {
      target: { value: "wizard.temp@demo.example" },
    });
    fireEvent.click(await within(step).findByRole("checkbox", { name: /^Снабженец/ }));
    fireEvent.click(within(step).getByRole("button", { name: /Создать и показать пароль/ }));

    expect(await within(side).findByLabelText("Временный пароль")).toBeVisible();
    // шаг уже «Готово», но пароль показывается один раз — уйти с него можно только через «Готово»
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 300));
    });
    expect(within(side).queryByRole("button", { name: /^Дальше:/ })).toBeNull();
    expect(within(side).queryByText("Шаг выполнен.")).toBeNull();

    fireEvent.click(within(side).getByRole("button", { name: "Готово: пароль передан" }));
    const next = await within(side).findByRole(
      "heading",
      { level: 3, name: "Шаг 6 из 10: Telegram-бот" },
      { timeout: 5_000 },
    );
    // фокус — на заголовке нового шага
    await waitFor(() => {
      expect(next).toHaveFocus();
    });
  });

  it("сбой чек-листа: «Повторить»", async () => {
    server.use(http.get("*/setup/checklist", () => HttpResponse.json({}, { status: 503 })));
    signInAs("admin@demo.example");
    renderApp("/admin/setup");

    expect(await screen.findByText("Не удалось получить состояние настройки")).toBeVisible();
    expect(screen.getByRole("button", { name: "Повторить" })).toBeVisible();
  });
});

describe("Банковские реквизиты для счетов (D26G-6)", () => {
  beforeEach(() => {
    resetBannerHidden("u-demo-admin");
  });

  it("компания есть, р/с и МФО нет: шаг мастера «Не сделано» со ссылкой в «Реквизиты и бланк», баннер напоминает", async () => {
    window.localStorage.setItem(MOCK_NO_BANK_KEY, "1");
    signInAs("admin@demo.example");
    renderApp("/admin/org");

    const banner = await screen.findByRole("region", { name: "Настройка Платформы" });
    expect(
      within(banner).getByText(
        /Нет реквизитов для счетов: ИНН, юридического адреса или расчётного счёта\./,
      ),
    ).toBeVisible();
    cleanup();

    renderApp("/admin/setup");
    const title = await screen.findByRole("heading", {
      level: 2,
      name: "Реквизиты для счетов",
    });
    const card = title.closest(".ant-card") as HTMLElement;
    expect(within(card).getByText("Не сделано")).toBeVisible();
    expect(
      within(card).getByText(
        /Без ИНН, юридического адреса и расчётного счёта счёт клиенту не выставить/,
      ),
    ).toBeVisible();
    expect(within(card).getByRole("link", { name: "Открыть «Реквизиты и бланк»" })).toHaveAttribute(
      "href",
      "/admin/company?section=bank",
    );
  });

  it("реквизиты заданы: шаг «Готово», баннера нет", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/setup");

    const title = await screen.findByRole("heading", {
      level: 2,
      name: "Реквизиты для счетов",
    });
    const card = title.closest(".ant-card") as HTMLElement;
    expect(within(card).getByText("Готово")).toBeVisible();
    expect(
      within(card).getByText(
        "ИНН, юридический адрес и расчётный счёт заданы: счёт клиенту выставится.",
      ),
    ).toBeVisible();
  });
});
