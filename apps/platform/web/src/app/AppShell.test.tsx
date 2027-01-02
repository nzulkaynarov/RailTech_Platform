import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createQueryClient } from "./queryClient";
import { HttpResponse, http } from "msw";
import { RouterProvider, createMemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "../test/server";
import { buildMe, endSession, readSession, startSession } from "../mocks/mockSession";
import { findUser } from "../mocks/fixtures/users";
import i18n from "../shared/i18n";
import { setViewportWidth } from "../test/viewport";
import { AppProviders } from "./providers";
import { routes } from "./router";
import { PANELS_STORAGE_KEY, usePanelsStore } from "./shell/panelsStore";

function renderAt(path: string) {
  const queryClient = createQueryClient({ retry: false, staleTime: 0 });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <AppProviders queryClient={queryClient}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return { router, queryClient };
}

function signIn(email: string) {
  const user = findUser(email);
  if (!user) throw new Error(`нет демо-пользователя ${email}`);
  startSession(user);
}

beforeEach(() => {
  window.localStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  endSession();
  vi.restoreAllMocks();
});

describe("вход и страж маршрутов", () => {
  it("без сессии любой адрес ведёт на «Вход» с возвратом на тот же URL", async () => {
    const { router } = renderAt("/crm/leads?panel=open");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Вход в Платформу" }),
    ).toBeVisible();
    expect(router.state.location.pathname).toBe("/login");
    expect(router.state.location.search).toBe("?next=%2Fcrm%2Fleads%3Fpanel%3Dopen");
  });

  it("при активной сессии «Вход» ведёт в очередь", async () => {
    signIn("manager@demo.example");
    const { router } = renderAt("/login");
    expect(await screen.findByRole("heading", { level: 1, name: "Задачи" })).toBeVisible();
    expect(router.state.location.pathname).toBe("/dashboard/queue");
  });

  it("сессия закончилась во время работы: экран входа с возвратом и сообщением", async () => {
    signIn("manager@demo.example");
    const { router, queryClient } = renderAt("/crm/leads");
    await screen.findByRole("heading", { level: 1, name: "Лиды" });
    endSession();
    await queryClient.invalidateQueries();
    await vi.waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    expect(router.state.location.search).toBe("?next=%2Fcrm%2Fleads&reason=expired");
    expect(await screen.findByText("Сессия истекла. Войдите снова.")).toBeVisible();
  });

  it("форма входа показывает текст ошибки по Error.code", async () => {
    renderAt("/login");
    fireEvent.change(await screen.findByLabelText("Электронная почта"), {
      target: { value: "disabled@demo.example" },
    });
    fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "anything" } });
    fireEvent.click(screen.getByRole("button", { name: "Войти" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Учётная запись отключена");
  });

  it("успешный вход ведёт в /dashboard/queue и открывает сессию", async () => {
    const { router } = renderAt("/login");
    fireEvent.change(await screen.findByLabelText("Электронная почта"), {
      target: { value: "director@demo.example" },
    });
    fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "anything" } });
    fireEvent.click(screen.getByRole("button", { name: "Войти" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Задачи" })).toBeVisible();
    expect(router.state.location.pathname).toBe("/dashboard/queue");
    expect(readSession()?.userId).toBe("u-demo-director");
  });

  it("must_change_password: любой адрес ведёт на смену пароля", async () => {
    signIn("new@demo.example");
    const { router } = renderAt("/crm/leads");
    expect(await screen.findByRole("heading", { level: 1, name: "Смена пароля" })).toBeVisible();
    expect(router.state.location.pathname).toBe("/change-password");
    expect(screen.queryByRole("navigation", { name: "Модули" })).not.toBeInTheDocument();
  });
});

describe("каркас на 1440", () => {
  it("неизвестный код модуля в Me.modules не роняет каркас: он пропускается", async () => {
    signIn("manager@demo.example");
    const session = readSession();
    const me = session ? buildMe(session) : undefined;
    if (!me) throw new Error("нет Me");
    server.use(
      http.get("*/me", () => HttpResponse.json({ ...me, modules: [...me.modules, "reports"] })),
    );
    renderAt("/dashboard/queue");
    expect(await screen.findByRole("heading", { level: 1, name: "Задачи" })).toBeVisible();
    const rail = screen.getByRole("navigation", { name: "Модули" });
    expect(within(rail).getAllByRole("link")).toHaveLength(6);
  });

  it("число задач из счётчиков меню — на значке «Главной» и в заголовке вкладки (ГЛ-2)", async () => {
    signIn("manager@demo.example");
    renderAt("/crm/leads");
    await screen.findByRole("heading", { level: 1, name: "Лиды" });
    const rail = screen.getByRole("navigation", { name: "Модули" });
    const home = await within(rail).findByRole("link", {
      name: /^Главная: требуют действия — \d+$/,
    });
    const count = home.querySelector("b")?.getAttribute("data-count") ?? "";
    expect(Number(count)).toBeGreaterThan(0);
    await waitFor(() => {
      expect(document.title).toMatch(new RegExp(`^\\(${count}\\) `));
    });
    // одно правило для всех модулей (УВЕД-1): значок есть там, где в разделах есть что-то, требующее действия
    expect(
      within(rail)
        .getByRole("link", { name: /^Операции/ })
        .querySelector("b"),
    ).toBeNull();
  });

  it("ЕВ-3б: счётчик `crm.messages` BFF входит в бейдж «Лидов», хотя раздела «Ждут ответа» в коде нет", async () => {
    server.use(
      http.get("*/menu-counters", () =>
        HttpResponse.json({
          items: [
            {
              module: "crm",
              section: "messages",
              count: 7,
              attention: true,
              view: "/crm/leads?view=unassigned",
            },
            // без вида: ни один экран не показывает эти строки — числа в меню нет
            { module: "eds", section: "inbox", count: 3, attention: true },
          ],
          sources: [],
        }),
      ),
    );
    signIn("manager@demo.example");
    renderAt("/crm/leads");
    const menu = await screen.findByRole("navigation", { name: "Разделы модуля" });
    await waitFor(() => {
      expect(within(menu).getByRole("link", { name: /^Лиды/ })).toHaveTextContent("7");
    });
    // пункт с числом открывает вид этого числа
    expect(within(menu).getByRole("link", { name: /^Лиды/ })).toHaveAttribute(
      "href",
      "/crm/leads?view=unassigned",
    );
    // на значке «Документов» — только «Ждут проверки» импорта (2): письма без вида не складываются
    const rail = screen.getByRole("navigation", { name: "Модули" });
    await waitFor(() => {
      expect(screen.getByTestId("rail-count-eds")).toHaveAttribute("data-count", "2");
    });
    expect(rail).toBeVisible();
  });

  it("«Импорт»: первая линия видит число своих импортов на проверке и открывает этот вид", async () => {
    signIn("registrar@demo.example");
    renderAt("/eds/documents");
    const menu = await screen.findByRole("navigation", { name: "Разделы модуля" });
    await waitFor(() => {
      expect(within(menu).getByRole("link", { name: /^Импорт/ })).toHaveTextContent("1");
    });
    expect(within(menu).getByRole("link", { name: /^Импорт/ })).toHaveAttribute(
      "href",
      "/eds/imports?view=mine_waiting",
    );
  });

  it("«Импорт»: без своих импортов на проверке и без права проверять чужие числа нет", async () => {
    // чужие ждут проверки (3), своих нет
    server.use(
      http.get("*/eds/imports/counts", () =>
        HttpResponse.json({
          all: 8,
          waiting: 3,
          mine: 0,
          mine_waiting: 0,
          partners: 1,
          unread: 0,
        }),
      ),
    );
    signIn("accountant@demo.example");
    renderAt("/eds/documents");
    const menu = await screen.findByRole("navigation", { name: "Разделы модуля" });
    // числа меню пришли: на значке «Главной» уже есть очередь
    await waitFor(() => {
      expect(screen.getByTestId("rail-count-dashboard")).toBeInTheDocument();
    });
    const imports = within(menu).getByRole("link", { name: /^Импорт/ });
    expect(imports).toHaveTextContent(/^Импорт$/);
    expect(imports).toHaveAttribute("href", "/eds/imports");
  });

  it("рейл — модули роли, подменю — разделы активного модуля, главное действие ведёт к лидам", async () => {
    signIn("manager@demo.example");
    renderAt("/crm/leads");
    expect(await screen.findByRole("heading", { level: 1, name: "Лиды" })).toBeVisible();

    const rail = screen.getByRole("navigation", { name: "Модули" });
    // буквы логотипа — из названия компании в настройках (задача «Н3»), приходят с `/setup/state`
    expect(
      await within(rail).findByRole("link", { name: "RT — RailTech (демо)" }),
    ).toHaveTextContent("RT");
    expect(
      within(rail)
        .getAllByRole("link")
        .map((a) => a.querySelector("span")?.textContent ?? a.textContent),
    ).toEqual(["RT", "Главная", "Контакты", "Документы", "Операции", "Органайзер"]);
    expect(within(rail).getByRole("link", { name: /^Контакты/ })).toHaveAttribute(
      "aria-current",
      "page",
    );

    const menu = screen.getByRole("navigation", { name: "Разделы модуля" });
    // Заголовок подменю — полное имя модуля без номера (UX-оценка 2026-10-27 §6.1), а не «2. CRM».
    expect(within(menu).getByText("Контакты")).toBeVisible();
    expect(within(menu).queryByText(/^\d+\.\s/)).not.toBeInTheDocument();
    const crumbs = screen.getByRole("navigation", { name: "Хлебные крошки" });
    expect(within(crumbs).getByRole("link", { name: "Контакты" })).toBeVisible();
    expect(
      within(menu)
        .getAllByRole("link")
        .map((a) => a.textContent.replace(/\d+, требует действия|\d+$/, "")),
    ).toEqual(["Лиды", "Контрагенты", "База знаний"]); // ЕВ-3а: «Почта» — в «Документах»
    expect(within(rail).getByRole("button", { name: "Создать" })).toBeVisible();
  });

  it("раздел вне роли — Forbidden, раздела нет в подменю, бокового окна нет", async () => {
    signIn("accountant@demo.example");
    renderAt("/crm/leads");
    expect(await screen.findByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    expect(screen.queryByRole("complementary", { name: "Боковое окно" })).not.toBeInTheDocument();
    // у бухгалтера CRM виден только через «Все клиенты…» (чтение) — раздела «Все лиды» в подменю нет
    const menu = screen.getByRole("navigation", { name: "Разделы модуля" });
    expect(within(menu).queryByText("Лиды")).not.toBeInTheDocument();
  });

  it("Admin по прямому URL для менеджера — Forbidden, а в рейле Admin нет", async () => {
    signIn("manager@demo.example");
    renderAt("/admin/roles");
    expect(await screen.findByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    expect(screen.queryByRole("link", { name: "Настройки" })).not.toBeInTheDocument();
  });

  it("умолчание CRM · Все лиды — боковое окно скрыто; «Показать панель» открывает его и пишет ?panel=open", async () => {
    signIn("manager@demo.example");
    const { router } = renderAt("/crm/leads");
    await screen.findByRole("heading", { level: 1, name: "Лиды" });
    expect(screen.queryByRole("complementary", { name: "Боковое окно" })).not.toBeInTheDocument();

    fireEvent.click(await screen.findByRole("button", { name: "Показать панель" }));
    expect(await screen.findByRole("complementary", { name: "Боковое окно" })).toBeVisible();
    expect(router.state.location.search).toContain("panel=open");
    expect(screen.getByRole("tab", { name: "Переписка" })).toBeVisible();
  });

  it("форма без таблицы: кнопки окна нет, пустое окно с «Объект не выбран» не открывается даже по ?panel=open (ЕВ-0)", async () => {
    signIn("manager@demo.example");
    renderAt("/eds/new?type=memo&panel=open");
    await screen.findByRole("heading", {
      level: 1,
      name: /^(Внутренний документ|Исходящее письмо|Новый документ)$/,
    });
    expect(screen.queryByRole("button", { name: "Показать панель" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Скрыть панель" })).toBeNull();
    expect(screen.queryByRole("complementary", { name: "Боковое окно" })).toBeNull();
    expect(screen.queryByText("Объект не выбран")).toBeNull();
  });

  it("«Люди» и список настроек: строка окно не наполняет — кнопки и окна нет даже по ?panel=open (ЕВ-0)", async () => {
    signIn("director@demo.example");
    renderAt("/chats/contacts?panel=open");
    await screen.findByRole("heading", { level: 1, name: "Люди" });
    expect(screen.queryByRole("button", { name: /Показать панель|Скрыть панель/ })).toBeNull();
    expect(screen.queryByText("Объект не выбран")).toBeNull();
    cleanup();
    renderAt("/admin/taxes?panel=open");
    await screen.findByRole("heading", { level: 1, name: "Налоги и валюты" });
    expect(screen.queryByRole("button", { name: /Показать панель|Скрыть панель/ })).toBeNull();
    expect(screen.queryByText("Объект не выбран")).toBeNull();
  });

  it("экран с таблицей: кнопка окна есть, пока строка не выбрана — подсказка в окне", async () => {
    signIn("manager@demo.example");
    renderAt("/crm/leads?panel=open");
    expect(await screen.findByRole("button", { name: "Скрыть панель" })).toBeVisible();
    expect(await screen.findByText("Объект не выбран")).toBeVisible();
  });

  it("подменю сворачивается, состояние пишется в localStorage по пользователю (одно на все разделы)", async () => {
    signIn("director@demo.example");
    renderAt("/dashboard/queue");
    await screen.findByRole("heading", { level: 1, name: "Задачи" });
    fireEvent.click(screen.getByRole("button", { name: "Свернуть меню" }));
    expect(screen.queryByRole("navigation", { name: "Разделы модуля" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Меню" })).toBeVisible();

    const stored = JSON.parse(window.localStorage.getItem(PANELS_STORAGE_KEY) ?? "{}") as Record<
      string,
      { menuOpen?: boolean }
    >;
    expect(stored["u-demo-director|*"]?.menuOpen).toBe(false);
  });

  it("если localStorage бросает, панели всё равно работают", async () => {
    signIn("director@demo.example");
    renderAt("/dashboard/queue");
    await screen.findByRole("heading", { level: 1, name: "Задачи" });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    fireEvent.click(screen.getByRole("button", { name: "Свернуть меню" }));
    expect(screen.queryByRole("navigation", { name: "Разделы модуля" })).not.toBeInTheDocument();
  });

  it("в меню аватара нет выбора роли: рейл — по всему делегированному", async () => {
    signIn("all@demo.example");
    renderAt("/dashboard/queue");
    await screen.findByRole("heading", { level: 1, name: "Задачи" });
    expect(
      within(screen.getByRole("navigation", { name: "Модули" })).getAllByRole("link"),
    ).toHaveLength(7);

    fireEvent.click(screen.getByRole("button", { name: /профиль и настройки/i }));
    expect(await screen.findByRole("menuitem", { name: "Профиль" })).toBeInTheDocument();
    expect(screen.queryByText("Активная роль")).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Администратор" })).not.toBeInTheDocument();
  });

  it("Ctrl+K фокусирует поиск, но не перехватывает ввод в других полях", async () => {
    signIn("director@demo.example");
    renderAt("/dashboard/queue");
    await screen.findByRole("heading", { level: 1, name: "Задачи" });
    const search = screen.getByRole("combobox", { name: "Глобальный поиск" });

    fireEvent.keyDown(document.body, { key: "k", ctrlKey: true });
    expect(search).toHaveFocus();

    const field = document.createElement("textarea");
    document.body.append(field);
    field.focus();
    const event = new KeyboardEvent("keydown", {
      key: "k",
      ctrlKey: true,
      bubbles: true,
      cancelable: true,
    });
    field.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);
    expect(field).toHaveFocus();
    field.remove();
  });

  it("неизвестный адрес — «Страница не найдена» внутри каркаса", async () => {
    signIn("manager@demo.example");
    renderAt("/crm/nothing");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Страница не найдена" }),
    ).toBeVisible();
    expect(screen.getByRole("navigation", { name: "Модули" })).toBeVisible();
  });
});

describe("узкие экраны", () => {
  it("390: нижняя панель модулей, подменю и боковое окно — Drawer", async () => {
    setViewportWidth(390);
    signIn("director@demo.example");
    renderAt("/dashboard/queue");
    await screen.findByRole("heading", { level: 1, name: "Задачи" });
    expect(screen.getAllByRole("navigation", { name: "Модули" })).toHaveLength(1);
    expect(screen.queryByRole("navigation", { name: "Разделы модуля" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Меню" }));
    expect(await screen.findByRole("navigation", { name: "Разделы модуля" })).toBeVisible();
  });

  it("390: Настройки в меню профиля у роли только с company.settings, без ресурса admin", async () => {
    setViewportWidth(390);
    signIn("manager@demo.example");
    const session = readSession();
    const me = session ? buildMe(session) : undefined;
    if (!me) throw new Error("нет Me");
    const resources: Record<string, string> = { ...me.resources };
    delete resources["admin"];
    server.use(
      http.get("*/me", () =>
        HttpResponse.json({
          ...me,
          modules: [...me.modules, "admin"],
          resources: { ...resources, "company.settings": "full" },
        }),
      ),
    );
    renderAt("/dashboard/queue");
    await screen.findByRole("heading", { level: 1, name: "Задачи" });
    const bar = screen.getByRole("navigation", { name: "Модули" });
    expect(within(bar).queryByRole("link", { name: "Настройки" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /профиль и настройки/ }));
    expect(await screen.findByRole("menuitem", { name: "Настройки" })).toBeInTheDocument();
  });

  it("1100: боковое окно — Drawer, закрыт по умолчанию", async () => {
    setViewportWidth(1100);
    signIn("director@demo.example");
    renderAt("/dashboard/queue");
    await screen.findByRole("heading", { level: 1, name: "Задачи" });
    expect(screen.queryByRole("tab", { name: "Сегодня" })).not.toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Модули" })).toBeVisible();
  });
});

describe("единая кнопка «Создать»", () => {
  it("окно с группами: виды по правам роли, у вида строка «что получится»", async () => {
    signIn("manager@demo.example");
    renderAt("/crm/leads");
    await screen.findByRole("heading", { level: 1, name: "Лиды" });
    const rail = screen.getByRole("navigation", { name: "Модули" });
    fireEvent.click(within(rail).getByRole("button", { name: "Создать" }));
    const dialog = await screen.findByRole("dialog", { name: "Создать" });
    expect(within(dialog).getByRole("heading", { name: "Продажи" })).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: /^Лид/ })).toHaveAttribute(
      "href",
      "/crm/leads?new=1&panel=open&tab=dialog",
    );
    expect(within(dialog).getByRole("link", { name: /^Заявка/ })).toHaveAttribute(
      "href",
      "/crm/clients?create=1&panel=open&tab=card",
    );
    expect(within(dialog).getByRole("link", { name: /^Внутренний документ/ })).toHaveAccessibleName(
      /Записка, заявление, отчёт/,
    );
    // кнопок без действия в окне нет: ни «Сообщение», ни «Поручение»
    expect(within(dialog).queryByText("Сообщение")).toBeNull();
    expect(dialog.querySelector("[aria-disabled]")).toBeNull();
    // чего роли нельзя — того в окне нет; расчёт у менеджера есть с 0.3 (FR-7), с 1.1 — ведёт к выбору заявки
    expect(within(dialog).queryByText("Входящий документ")).toBeNull();
    expect(within(dialog).getByText("Расчёт").closest("a")).toHaveAttribute(
      "href",
      "/erp/requests?mine=1&new=calc",
    );
  });
});
