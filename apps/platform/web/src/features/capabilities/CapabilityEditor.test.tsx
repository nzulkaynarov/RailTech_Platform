import { readCapEdits, writeCapEdits } from "../../mocks/fixtures/capEdits";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { resetEmployees } from "../../mocks/fixtures/employees";
import { resetRoles } from "../../mocks/fixtures/roles";
import { endSession } from "../../mocks/mockSession";
import i18n from "../../shared/i18n";
import { forgetStepUp } from "../../shared/api/stepUp";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";
import { setViewportWidth } from "../../test/viewport";

// ACCESS-PERSON-PAGE: правка возможностей на месте — шкала в строке, «вместе с этим», свежий код при повышении, затенённые строки.
const STEP_UP = "rt-pf-mock-step-up";
const LIMITS = "rt-pf-mock-limits";

beforeEach(() => {
  window.localStorage.clear();
  forgetStepUp();
  resetEmployees();
  resetRoles();
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  cleanup();
  endSession();
});

async function openPerson(id = "u-demo-manager") {
  signInAs("admin@demo.example");
  renderApp(`/admin/org/${id}`);
  const page = await screen.findByTestId("cap-page");
  await within(page).findByTestId("cap-rows");
  return page;
}

const row = (page: HTMLElement, key: string): HTMLElement =>
  page.querySelector<HTMLElement>(`[data-capability="${key}"]`) as HTMLElement;
const radio = (page: HTMLElement, key: string, name: string) =>
  within(row(page, key)).getByRole<HTMLInputElement>("radio", { name });

describe("правка возможностей на странице человека", () => {
  it("шкала — радио; уровней, которых у строки нет, нет; галочек ролей нет", async () => {
    const page = await openPerson();
    expect(within(row(page, "warehouse")).queryByRole("radio", { name: "Решать" })).toBeNull();
    expect(within(row(page, "quote")).getByRole("radio", { name: "Решать" })).toBeVisible();
    expect(radio(page, "leads", "Работать").checked).toBe(true);
    expect(within(page).queryByRole("button", { name: "Изменить роли" })).toBeNull();
    // галочек ролей нет; единственная галочка — отметка-ограничение строки «Каталог»
    const boxes = within(within(page).getByTestId("cap-rows")).getAllByRole("checkbox");
    expect(boxes).toHaveLength(1);
    expect(boxes[0]).toHaveAccessibleName("Каталог: свои карточки и назначенные поставщики");
  });

  it("отметка «Каталог: свои карточки…»: ограничение не просит код, сохраняется и видна после обновления", async () => {
    window.localStorage.setItem(STEP_UP, "1");
    const page = await openPerson();
    const box = within(page).getByRole<HTMLInputElement>("checkbox", {
      name: "Каталог: свои карточки и назначенные поставщики",
    });
    expect(box.checked).toBe(false);
    fireEvent.click(box);
    const bar = await screen.findByRole("region", { name: "Несохранённые изменения" });
    expect(within(bar).getByText(/Изменено: 1/)).toBeVisible();
    expect(bar).toHaveTextContent("Каталог: свои карточки и назначенные поставщики» — включено");
    await waitFor(() => {
      expect(within(bar).getByRole("button", { name: "Сохранить" })).toBeEnabled();
    });
    fireEvent.click(within(bar).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Несохранённые изменения" })).toBeNull();
    });
    expect(screen.queryByLabelText("Код из приложения или резервный")).toBeNull();
    expect(box.checked).toBe(true);
    expect(readCapEdits()["u-demo-manager"]?.flags?.["catalog_own_only"]).toBe(true);
  });

  it("повышение: «вместе с этим», свежий код, сохранилось", async () => {
    window.localStorage.setItem(STEP_UP, "1");
    // у администратора включён второй фактор: окно спрашивает код, а не ведёт в профиль
    window.localStorage.setItem(
      "rt-pf-mock-2fa",
      JSON.stringify({
        "u-demo-admin": { enabled: true, enabledAt: "2026-01-01", backup: [], remembered: false },
      }),
    );
    const page = await openPerson();
    fireEvent.click(radio(page, "quote", "Решать"));
    const bar = await screen.findByRole("region", { name: "Несохранённые изменения" });
    expect(within(bar).getByText(/Изменено: 1/)).toBeVisible();
    await waitFor(() => {
      expect(within(bar).getByRole("button", { name: "Сохранить" })).toBeEnabled();
    });
    fireEvent.click(within(bar).getByRole("button", { name: "Сохранить" }));
    // сервер просит свежий код: окно «Введите код из приложения»
    const code = await screen.findByLabelText("Код из приложения или резервный");
    fireEvent.change(code, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Подтвердить" }));
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Несохранённые изменения" })).toBeNull();
    });
    expect(radio(page, "quote", "Решать").checked).toBe(true);
    expect(readCapEdits()["u-demo-manager"]?.levels).toEqual({ quote: "decide" });
  });

  it("понижение: код не спрашивается, «вместе с этим» показано до сохранения", async () => {
    window.localStorage.setItem(STEP_UP, "1");
    const page = await openPerson();
    fireEvent.click(radio(page, "requests", "Смотреть"));
    const together = await screen.findByTestId("cap-together");
    expect(together).toHaveTextContent("Вместе с этим изменится:");
    const bar = screen.getByRole("region", { name: "Несохранённые изменения" });
    await waitFor(() => {
      expect(within(bar).getByRole("button", { name: "Сохранить" })).toBeEnabled();
    });
    fireEvent.click(within(bar).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Несохранённые изменения" })).toBeNull();
    });
    expect(screen.queryByLabelText("Код из приложения или резервный")).toBeNull();
    expect(radio(page, "requests", "Смотреть").checked).toBe(true);
  });

  it("«Отменить» снимает правки без запроса записи", async () => {
    const page = await openPerson();
    fireEvent.click(radio(page, "leads", "Смотреть"));
    const bar = await screen.findByRole("region", { name: "Несохранённые изменения" });
    fireEvent.click(within(bar).getByRole("button", { name: "Отменить" }));
    expect(radio(page, "leads", "Работать").checked).toBe(true);
    expect(readCapEdits()["u-demo-manager"]).toBeUndefined();
  });

  it("затенённая строка не выбирается и не уходит на сервер; причина — текст правила выдачи", async () => {
    window.localStorage.setItem(
      LIMITS,
      JSON.stringify({ cannotManage: [], cannotGrant: [], capMax: { quote: "work" } }),
    );
    const page = await openPerson();
    expect(radio(page, "quote", "Решать").disabled).toBe(true);
    expect(radio(page, "quote", "Смотреть").disabled).toBe(false);
    expect(within(row(page, "quote")).getByText("Доступ выше вашего")).toBeVisible();
    // «только владельцу»: строка вообще не правится
    expect(radio(page, "exceptional", "Нет").disabled).toBe(true);
    fireEvent.click(radio(page, "quote", "Решать"));
    expect(screen.queryByRole("region", { name: "Несохранённые изменения" })).toBeNull();
  });

  it("строка, которая отдельно не выдаётся (реестр, «только владельцу»): причина нейтральная, не «Доступ выше вашего»", async () => {
    const page = await openPerson();
    for (const key of ["registry", "exceptional"]) {
      expect(radio(page, key, "Нет").disabled).toBe(true);
      expect(within(row(page, key)).getByText("Отдельно не выдаётся")).toBeVisible();
      expect(within(row(page, key)).queryByText("Доступ выше вашего")).toBeNull();
    }
  });

  it("двойной щелчок по «Сохранить» отправляет одну запись, а не две", async () => {
    const page = await openPerson();
    fireEvent.click(radio(page, "leads", "Смотреть"));
    const bar = await screen.findByRole("region", { name: "Несохранённые изменения" });
    await waitFor(() => {
      expect(within(bar).getByRole("button", { name: "Сохранить" })).toBeEnabled();
    });
    let writes = 0;
    const count = ({ request }: { request: Request }) => {
      if (request.method === "PUT" && request.url.includes("/capabilities")) writes += 1;
    };
    server.events.on("request:start", count);
    const save = within(bar).getByRole("button", { name: "Сохранить" });
    fireEvent.click(save);
    fireEvent.click(save);
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Несохранённые изменения" })).toBeNull();
    });
    server.events.removeListener("request:start", count);
    expect(writes).toBe(1);
    expect(screen.queryByText("Данные изменились, обновите.")).toBeNull();
  });

  it("человек выше уровня читающего: вся шкала затенена", async () => {
    window.localStorage.setItem(
      LIMITS,
      JSON.stringify({ cannotManage: ["u-demo-director"], cannotGrant: [] }),
    );
    const page = await openPerson("u-demo-director");
    for (const input of within(page).getAllByRole("radio")) expect(input).toBeDisabled();
  });

  it("устаревшая версия: «Данные изменились, обновите», правки не теряются, после обновления сохраняются", async () => {
    const page = await openPerson();
    fireEvent.click(radio(page, "quote", "Смотреть"));
    const bar = await screen.findByRole("region", { name: "Несохранённые изменения" });
    await waitFor(() => {
      expect(within(bar).getByRole("button", { name: "Сохранить" })).toBeEnabled();
    });
    // другой администратор успел сохранить: версия личной строки выросла
    writeCapEdits("u-demo-manager", { version: 5, levels: {} });
    fireEvent.click(within(bar).getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("Данные изменились, обновите.")).toBeVisible();
    expect(radio(page, "quote", "Смотреть").checked).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
    await waitFor(() => {
      expect(screen.queryByText("Данные изменились, обновите.")).toBeNull();
    });
    expect(radio(page, "quote", "Смотреть").checked).toBe(true);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Сохранить" })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Несохранённые изменения" })).toBeNull();
    });
    expect(readCapEdits()["u-demo-manager"]?.version).toBe(6);
  });

  it("нет личной строки (версия 0): одна строка «Добавится», даже понижение просит код и заводит строку", async () => {
    window.localStorage.setItem(STEP_UP, "1");
    window.localStorage.setItem(
      "rt-pf-mock-2fa",
      JSON.stringify({
        "u-demo-admin": { enabled: true, enabledAt: "2026-01-01", backup: [], remembered: false },
      }),
    );
    window.localStorage.setItem(
      "rt-pf-mock-limits",
      JSON.stringify({ cannotManage: [], cannotGrant: [], noPersonalRow: ["u-demo-manager"] }),
    );
    const page = await openPerson();
    expect(screen.queryByText(/ещё не заведены/)).toBeNull();
    expect(radio(page, "quote", "Смотреть").disabled).toBe(false);
    // Понижение: у существующей строки код не спросили бы, при заведении строки — спрашивают
    fireEvent.click(radio(page, "requests", "Смотреть"));
    const adds = await screen.findByTestId("cap-adds");
    expect(adds).toHaveTextContent(
      "Сохранение заведёт личные права. Добавится: загрузка файлов, просмотр людей и компаний",
    );
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Сохранить" })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    const code = await screen.findByLabelText("Код из приложения или резервный");
    fireEvent.change(code, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Подтвердить" }));
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Несохранённые изменения" })).toBeNull();
    });
    expect(readCapEdits()["u-demo-manager"]?.version).toBe(1);
  });

  it.each(["admin", "erp_roles"] as const)(
    "строку лениво не завести (%s): ни строк, ни сводки — только объяснение со ссылкой на роли",
    async (kind) => {
      window.localStorage.setItem(
        "rt-pf-mock-limits",
        JSON.stringify({
          cannotManage: [],
          cannotGrant: [],
          accessRefusal: { "u-demo-manager": kind },
        }),
      );
      signInAs("admin@demo.example");
      renderApp("/admin/org/u-demo-manager");
      const note = await screen.findByTestId("cap-not-editable");
      expect(note).toHaveTextContent(
        "Права задаёт набор ролей — измените его в разделе Роли и права",
      );
      expect(within(note).getByRole("link", { name: "Роли и права" })).toHaveAttribute(
        "href",
        "/admin/roles",
      );
      expect(screen.queryAllByRole("radio")).toHaveLength(0);
      expect(screen.queryByText("Ведёт")).toBeNull();
      expect(screen.queryByRole("button", { name: "Сохранить" })).toBeNull();
    },
  );

  it("отказ «выше своего уровня» — текст правила выдачи; «последний владелец» — понятной строкой", async () => {
    const page = await openPerson();
    server.use(
      http.put("*/admin/users/:id/capabilities", () =>
        HttpResponse.json(
          {
            code: "FORBIDDEN",
            message: "x",
            source: "crm",
            details: {
              reason: "grant_exceeds_own",
              kind: "target",
              sections: ["owner"],
              fields: [],
            },
          },
          { status: 403 },
        ),
      ),
    );
    fireEvent.click(radio(page, "leads", "Смотреть"));
    let bar = await screen.findByRole("region", { name: "Несохранённые изменения" });
    await waitFor(() => {
      expect(within(bar).getByRole("button", { name: "Сохранить" })).toBeEnabled();
    });
    fireEvent.click(within(bar).getByRole("button", { name: "Сохранить" }));
    expect(
      await screen.findByText("Нельзя менять сотрудника с доступом выше вашего."),
    ).toBeVisible();

    server.use(
      http.put("*/admin/users/:id/capabilities", () =>
        HttpResponse.json(
          { code: "LAST_ADMIN", message: "x", source: "crm", details: {} },
          { status: 409 },
        ),
      ),
    );
    bar = screen.getByRole("region", { name: "Несохранённые изменения" });
    fireEvent.click(within(bar).getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText(/последнего администратора/)).toBeVisible();
  });

  it("предупреждение «никто не решает» из предпросмотра — словами", async () => {
    server.use(
      http.post("*/admin/users/:id/capabilities/preview", () =>
        HttpResponse.json({
          reached: { payments: "view" },
          together: [],
          raises: false,
          warnings: [{ code: "nobody_decides", capability: "payments" }],
        }),
      ),
    );
    const page = await openPerson("u-demo-accountant");
    fireEvent.click(radio(page, "payments", "Смотреть"));
    const warn = await screen.findByTestId("cap-change-warning");
    expect(warn).toHaveTextContent("«Оплаты»: никто не решает.");
  });

  it("пометка «Владелец платформы» — только тег, без действия", async () => {
    const page = await openPerson("u-demo-admin");
    expect(within(page).getByText("Владелец платформы")).toBeVisible();
    expect(within(page).queryByRole("button", { name: /Владелец платформы/ })).toBeNull();
  });
});
