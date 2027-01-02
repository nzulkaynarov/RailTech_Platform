import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { resetEmployees } from "../../mocks/fixtures/employees";
import { resetRoles } from "../../mocks/fixtures/roles";
import { endSession } from "../../mocks/mockSession";
import i18n from "../../shared/i18n";
import { renderApp, signInAs } from "../../test/renderApp";
import { setViewportWidth } from "../../test/viewport";
import { findMissing } from "./model";
import type { EmployeeCapabilities } from "../../shared/api/generated/model";

// ДОСТ-1: «Кто что может», карточка человека, «Мои возможности», «Нет возможности». Только чтение, MSW.
beforeEach(() => {
  window.localStorage.clear();
  resetEmployees();
  resetRoles();
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  cleanup();
  endSession();
});

describe("Кто что может", () => {
  it("«Кто что может» — пять областей сделки в строках, уровни, подпись и «отвечает за»; область раскрывается", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/org?view=matrix");

    const table = await screen.findByRole("table", { name: "Что может каждый сотрудник" });
    expect(screen.getByRole("heading", { level: 1, name: "Сотрудники" })).toBeVisible();
    for (const area of [
      "Лиды и клиенты",
      "Заявки и расчёт",
      "КП и договор",
      "Оплата и документы",
      "Настройки",
    ]) {
      expect(within(table).getByRole("button", { name: new RegExp(area) })).toBeVisible();
    }
    // в строках областей пометки «не всё» нет — она живёт на строках возможностей; ни подсказок, ни шагов
    expect(within(table).queryByText("не всё")).toBeNull();
    expect(screen.queryByText(/Нажмите на имя/)).toBeNull();
    expect(within(table).queryByText(/шаг/)).toBeNull();
    // возможности свёрнуты: «Оплаты» видно только после раскрытия области
    expect(within(table).queryByRole("rowheader", { name: "Оплаты" })).toBeNull();
    fireEvent.click(within(table).getByRole("button", { name: /Оплата и документы/ }));
    const payments = within(table)
      .getByRole("rowheader", { name: "Оплаты" })
      .closest('[role="row"]') as HTMLElement;
    expect(within(payments).getAllByText("Решать").length).toBeGreaterThan(0);
    expect(within(payments).getAllByText("Смотреть").length).toBeGreaterThan(0);
    // в строках «Подписывает» и «Отвечает за» — одно короткое значение, подробности в подсказке
    expect(within(table).getByText("Подписывает")).toBeVisible();
    expect(within(table).getByText("Отвечает за")).toBeVisible();
    expect(within(table).queryByRole("button", { name: "Решать" })).toBeNull();
  });

  it("страница открывается списком; «Кто что может» — вторая вкладка, имя в таблице открывает страницу человека", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/org");
    expect(
      await screen.findByRole("link", { name: "Открыть карточку: Демо Менеджеров" }),
    ).toBeVisible();
    expect(screen.queryByRole("table", { name: "Что может каждый сотрудник" })).toBeNull();

    fireEvent.click(screen.getByRole("radio", { name: "Кто что может" }));
    fireEvent.click(await screen.findByRole("link", { name: "Открыть: Демо Менеджеров" }));
    expect(await screen.findByTestId("cap-page")).toBeVisible();
    expect(await screen.findByRole("heading", { level: 1, name: "Демо Менеджеров" })).toBeVisible();
  });

  it("директор видит таблицу без кнопки «Пригласить»", async () => {
    signInAs("director@demo.example");
    renderApp("/admin/org?view=matrix");
    await screen.findByRole("table", { name: "Что может каждый сотрудник" });
    expect(screen.queryByRole("button", { name: "Добавить сотрудника" })).toBeNull();
  });
});

describe("Что может этот человек", () => {
  it("старый адрес ведёт на страницу; страница человека — таблица, подпись, области, замещение", async () => {
    signInAs("admin@demo.example");
    // старый адрес с ?employee= ведёт на страницу человека
    renderApp("/admin/org?employee=u-demo-manager&panel=open&view=list");
    expect(await screen.findByTestId("cap-page")).toBeVisible();
    expect(screen.queryByTestId("cap-card")).toBeNull();
    cleanup();
    endSession();

    signInAs("admin@demo.example");
    renderApp("/admin/org/u-demo-manager");
    const page = await screen.findByTestId("cap-page");
    const contract = (await within(page).findByTestId("cap-rows")).querySelector(
      '[data-capability="contract"]',
    ) as HTMLElement;
    // CONTRACT-ROLE: менеджер продаж ведёт проект — раздел «Проекты» у роли «Менеджер» полный
    expect(within(contract).getByText("Работать")).toBeVisible();
    fireEvent.click(within(contract).getByRole("button"));
    expect(
      within(contract).getByText("готовить договор по шаблону и отправлять клиенту"),
    ).toBeVisible();
    expect(contract.querySelectorAll(".pf-cap-action-off").length).toBeGreaterThan(0);
    expect(within(contract).getByText(/Из роли: Менеджер/)).toBeVisible();
    expect(within(page).getByTestId("cap-signing")).toBeVisible();
    expect(within(page).getByTestId("cap-zones")).toBeVisible();
    expect(within(page).getByTestId("employee-deputy")).toBeVisible();
  });

  it("только чтение (директор), права задаёт набор ролей: объяснение со ссылкой, а не строки «Нет»", async () => {
    window.localStorage.setItem(
      "rt-pf-mock-limits",
      JSON.stringify({
        cannotManage: [],
        cannotGrant: [],
        accessRefusal: { "u-demo-manager": "admin" },
      }),
    );
    signInAs("director@demo.example");
    renderApp("/admin/org/u-demo-manager");
    const note = await screen.findByTestId("cap-not-editable");
    expect(note).toHaveTextContent(
      "Права задаёт набор ролей — измените его в разделе Роли и права",
    );
    expect(within(note).getByRole("link", { name: "Роли и права" })).toBeVisible();
    expect(screen.queryByTestId("cap-rows")).toBeNull();
    expect(document.querySelector("[data-capability]")).toBeNull();
  });
});

describe("Мои возможности", () => {
  it("профиль: те же данные про себя, только чтение", async () => {
    signInAs("manager@demo.example");
    renderApp("/me?part=capabilities");

    const mine = await screen.findByTestId("my-capabilities");
    expect(within(mine).queryByText("Что я делаю")).toBeNull();
    expect(within(mine).queryByText("Что я решаю")).toBeNull();
    expect(within(mine).queryByText(/Что вы можете делать в Платформе сегодня/)).toBeNull();
    expect(within(mine).queryByText(/шаг/)).toBeNull();
    const leads = mine.querySelector('[data-capability="leads"]') as HTMLElement;
    expect(within(leads).getByText("Работать")).toBeVisible();
    const staff = mine.querySelector('[data-capability="staff"]') as HTMLElement;
    expect(within(staff).getByText("Нет")).toBeVisible();
    // свои подпись и зоны читает любой сотрудник: у менеджера их нет — так и сказано, блоки не пропадают
    expect(within(mine).getByTestId("cap-signing")).toHaveTextContent("по доверенности");
    expect(within(mine).getByTestId("cap-zones")).toBeVisible();
    expect(within(mine).getByRole("button", { name: "Попросить возможность" })).toBeEnabled();
  });
});

describe("Нет возможности", () => {
  it("«Нет доступа» называет недостающую возможность, а «Попросить» несёт её название в обращении", async () => {
    signInAs("manager@demo.example");
    renderApp("/admin/org");

    expect(
      await screen.findByRole("heading", {
        level: 2,
        name: "У вас нет возможности «Сотрудники и возможности»",
      }),
    ).toBeVisible();
    expect(
      screen.getByText(/Чтобы здесь смотреть, нужна возможность «Сотрудники и возможности»\./),
    ).toBeVisible();
    // ACCESS-HINT: называем тех, кто может (держатели раздела); администратор Платформы по имени не назван
    const who = await screen.findByText(/Это могут: .+\./);
    expect(who).toBeVisible();
    expect(who).not.toHaveTextContent("Демо Админов");
    expect(screen.queryByText(/Выдают возможности/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Попросить возможность" }));
    expect(
      await screen.findByDisplayValue(
        "Прошу разрешить мне здесь смотреть: возможность «Сотрудники и возможности».",
      ),
    ).toBeInTheDocument();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  });
});

describe("findMissing", () => {
  const data = {
    groups: [
      {
        key: "g",
        rows: [
          {
            key: "payments",
            name: { ru: "Оплаты", uz: "", en: "" },
            level: "view",
            levels: [
              {
                level: "view",
                actions: [{ key: "read", gates: ["eds.payments:read"], on: true }],
              },
              {
                level: "decide",
                actions: [{ key: "confirm", gates: ["eds.payments:full"], on: false }],
              },
            ],
          },
        ],
      },
    ],
  } as unknown as EmployeeCapabilities;

  it("чтение раздела — «смотреть», изменение — решающее действие с тем же условием", () => {
    expect(findMissing(data, ["eds.payments"], "read")?.needed).toBe("view");
    expect(findMissing(data, ["eds.payments"], "full")?.needed).toBe("decide");
    expect(findMissing(data, ["eds.payments"], "full")?.current).toBe("view");
  });

  it("раздела нет в каталоге — ничего не выдумываем", () => {
    expect(findMissing(data, ["nothing"], "read")).toBeNull();
  });
});
