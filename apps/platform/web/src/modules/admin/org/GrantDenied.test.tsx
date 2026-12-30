import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { readEmployees, writeEmployees } from "../../../mocks/fixtures/employees";
import { ROLE_ID } from "../../../mocks/fixtures/roles";
import { endSession } from "../../../mocks/mockSession";
import { patchProfile } from "../../../mocks/profileStore";
import i18n from "../../../shared/i18n";
import { chooseOption } from "../../../test/fields";
import { renderApp, signInAs } from "../../../test/renderApp";
import { server } from "../../../test/server";
import { setViewportWidth } from "../../../test/viewport";

/**
 * Правило «выдавать права не выше своих» (ADR-0033 п. 6, ACCESS-GRANT-LIMIT-UI): на 403 `grant_exceeds_own` каждое действие
 * карточки сотрудника и экрана ролей показывает ТЕКСТ СЕРВЕРА (что именно нельзя), а не общее «Не получилось». Тест
 * перебирает действия: новое действие без общего разбора ошибки здесь красное.
 */
const TARGET_DENIED = "Нельзя менять сотрудника с доступом выше вашего.";
const GRANT_DENIED = "Вы не можете выдать больше, чем имеете сами: права владельца платформы.";
const GENERIC = /Не получилось|Не удалось/;

const denial = (kind: string) =>
  HttpResponse.json(
    {
      code: "FORBIDDEN",
      message: "grant",
      source: "crm",
      details: { reason: "grant_exceeds_own", kind, sections: ["owner"], fields: [] },
    },
    { status: 403 },
  );

/** Все записи по сотрудникам и ролям отвечают отказом правила; чтение — как в моке. */
function denyEverything(kind: string) {
  server.use(
    http.all("*/admin/users/*", ({ request }) =>
      request.method === "GET" ? undefined : denial(kind),
    ),
    http.all("*/admin/roles/*", ({ request }) =>
      request.method === "GET" ? undefined : denial(kind),
    ),
  );
}

const renderAt = (path: string) => renderApp(path);

async function page(): Promise<HTMLElement> {
  return screen.findByTestId("cap-page");
}

const button = async (name: string | RegExp) => within(await page()).findByRole("button", { name });

beforeEach(() => {
  window.localStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
  signInAs("admin@demo.example");
});
afterEach(() => {
  endSession();
});

async function expectDenied(text: string) {
  const alert = await within(await page()).findByText(text);
  expect(alert).toBeVisible();
  expect(within(await page()).queryByText(GENERIC)).toBeNull();
}

describe("отказ правила уровня говорит правду во всех действиях карточки", () => {
  it("служебная учётная запись: флажок и текст отказа сервера", async () => {
    denyEverything("target");
    renderAt("/admin/org/u-demo-supply");
    fireEvent.click(
      await within(await page()).findByRole("checkbox", { name: /Служебная учётная запись/ }),
    );
    await expectDenied(TARGET_DENIED);
  });

  it("сброс пароля по почте", async () => {
    denyEverything("target");
    renderAt("/admin/org/u-demo-supply");
    fireEvent.click(await button("Сбросить пароль"));
    fireEvent.click(await button("Сбросить и отправить письмо"));
    await expectDenied(TARGET_DENIED);
  });

  it("сброс пароля временным паролем", async () => {
    denyEverything("target");
    renderAt("/admin/org/u-demo-supply");
    fireEvent.click(await button("Сбросить пароль"));
    fireEvent.click(await within(await page()).findByRole("radio", { name: "Временным паролем" }));
    fireEvent.click(await button("Выдать пароль"));
    await expectDenied(TARGET_DENIED);
  });

  it("сброс второго фактора", async () => {
    denyEverything("target");
    renderAt("/admin/org/u-demo-supply");
    fireEvent.click(await button("Сбросить второй фактор"));
    fireEvent.change(await within(await page()).findByLabelText("Причина"), {
      target: { value: "потерян телефон" },
    });
    fireEvent.click(await button("Сбросить"));
    await expectDenied(TARGET_DENIED);
  });

  it("сброс второго фактора тому, у кого его нет: окно говорит это и не предлагает сброс", async () => {
    server.use(
      http.post("*/admin/users/:id/second-factor/reset", () =>
        HttpResponse.json(
          {
            code: "VALIDATION_ERROR",
            message: "second factor is not enabled",
            details: { reason: "second_factor_not_enabled" },
          },
          { status: 422 },
        ),
      ),
    );
    renderAt("/admin/org/u-demo-supply");
    fireEvent.click(await button("Сбросить второй фактор"));
    fireEvent.change(await within(await page()).findByLabelText("Причина"), {
      target: { value: "потерян телефон" },
    });
    fireEvent.click(await button("Сбросить"));

    expect(await screen.findByText(/Сбрасывать нечего/)).toBeInTheDocument();
    const dialog = within(await page());
    expect(dialog.queryByRole("button", { name: "Сбросить" })).toBeNull();
    expect(dialog.queryByLabelText("Причина")).not.toBeVisible();
    expect(dialog.getByRole("button", { name: "Закрыть" })).toBeInTheDocument();
  });

  it("повторное приглашение", async () => {
    denyEverything("target");
    renderAt("/admin/org/u-demo-new");
    fireEvent.click(await button("Отправить приглашение снова"));
    await expectDenied(TARGET_DENIED);
  });

  it("отключение", async () => {
    denyEverything("target");
    renderAt("/admin/org/u-demo-supply");
    fireEvent.click(await button("Отключить сотрудника"));
    fireEvent.click(await button("Отключить"));
    await expectDenied(TARGET_DENIED);
  });

  it("повтор выдачи доступа в ERP", async () => {
    writeEmployees(
      readEmployees().map((e) =>
        e.id === "u-demo-supply" ? { ...e, erp_sync: "error" as const } : e,
      ),
    );
    denyEverything("target");
    renderAt("/admin/org/u-demo-supply");
    fireEvent.click(await button("Повторить"));
    expect(await screen.findByText(TARGET_DENIED)).toBeVisible();
  });

  it("возможности: выдача выше уровня называет, чего не хватает", async () => {
    denyEverything("grant");
    renderAt("/admin/org/u-demo-supply");
    const card = within(await page());
    const row = (await card.findByTestId("cap-rows")).querySelector(
      '[data-capability="quote"]',
    ) as HTMLElement;
    fireEvent.click(within(row).getByRole("radio", { name: "Решать" }));
    await waitFor(() => {
      expect(card.getByRole("button", { name: "Сохранить" })).toBeEnabled();
    });
    fireEvent.click(card.getByRole("button", { name: "Сохранить" }));
    await expectDenied(GRANT_DENIED);
  });

  it("должность", async () => {
    denyEverything("target");
    renderAt("/admin/org/u-demo-supply");
    fireEvent.click(await button("Изменить должность"));
    await chooseOption(
      await within(await page()).findByLabelText("Должность"),
      "Менеджер по продажам",
    );
    fireEvent.click(await button("Сохранить"));
    await expectDenied(TARGET_DENIED);
  });

  it("замещение: снять", async () => {
    patchProfile("u-demo-supply", {
      deputy: { id: "u-demo-manager", date_from: "2026-12-01", date_to: "2026-12-30" },
    });
    denyEverything("target");
    renderAt("/admin/org/u-demo-supply");
    fireEvent.click(await button("Снять замещение"));
    await expectDenied(TARGET_DENIED);
  });

  it("замещение: поставить", async () => {
    denyEverything("target");
    renderAt("/admin/org/u-demo-supply");
    const deputy = await within(await page()).findByTestId("employee-deputy");
    fireEvent.mouseDown(within(deputy).getByRole("combobox", { name: "Кто замещает" }));
    fireEvent.click(
      await waitFor(() => {
        const found = document.querySelector('.ant-select-item-option[title^="Демо Директоров"]');
        expect(found).not.toBeNull();
        return found as Element;
      }),
    );
    const year = String(new Date().getFullYear() + 1);
    for (const [label, value] of [
      ["С даты", `01.12.${year}`],
      ["По дату", `10.12.${year}`],
    ] as const) {
      const input = screen.getByLabelText(label);
      fireEvent.mouseDown(input);
      fireEvent.change(input, { target: { value } });
      fireEvent.keyDown(input, { key: "Enter", code: "Enter", keyCode: 13, charCode: 13 });
      fireEvent.blur(input);
    }
    fireEvent.click(within(deputy).getByRole("button", { name: /Назначить$/ }));
    await expectDenied(TARGET_DENIED);
  }, 20_000);

  it("создать сотрудника с ролью из списка", async () => {
    denyEverything("grant");
    renderAt("/admin/org?invite=open&panel=open");
    fireEvent.change(await screen.findByLabelText("Имя и фамилия"), {
      target: { value: "Новый Сотрудник" },
    });
    fireEvent.change(screen.getByLabelText("Электронная почта"), {
      target: { value: "new@demo.example" },
    });
    fireEvent.click(await screen.findByRole("checkbox", { name: /^Директор/ }));
    fireEvent.click(screen.getByRole("button", { name: "Отправить приглашение" }));
    expect(await screen.findByText(GRANT_DENIED)).toBeVisible();
    expect(screen.queryByText(GENERIC)).toBeNull();
  }, 20_000);
});

describe("отказ правила уровня на экране ролей", () => {
  const panelEl = () =>
    waitFor(() => {
      const element = document.getElementById("pf-context-panel");
      if (!element) throw new Error("боковое окно ещё не появилось");
      return element;
    });

  it("сохранение роли выше своего уровня — текст сервера", async () => {
    denyEverything("grant");
    renderApp(`/admin/roles?role=${ROLE_ID.MANAGER}&panel=open&tab=role`);
    const panel = await panelEl();
    fireEvent.change(await within(panel).findByLabelText("Название"), {
      target: { value: "Продажи" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Сохранить роль" }));
    expect(await within(panel).findByText(GRANT_DENIED)).toBeVisible();
    expect(within(panel).queryByText(GENERIC)).toBeNull();
  });

  it("удаление роли, которую держит сотрудник выше уровня — текст сервера", async () => {
    writeEmployees(
      readEmployees().map((e) => ({
        ...e,
        role_ids: e.role_ids.filter((id) => id !== ROLE_ID.ENGINEER),
      })),
    );
    denyEverything("holder");
    renderApp(`/admin/roles?role=${ROLE_ID.ENGINEER}&panel=open&tab=role`);
    const panel = await panelEl();
    fireEvent.click(await within(panel).findByRole("button", { name: "Удалить роль" }));
    fireEvent.click(within(panel).getByRole("button", { name: "Удалить" }));
    expect(await within(panel).findByText(/Эту роль держит сотрудник/)).toBeVisible();
  });

  it("создание роли выше своего уровня — текст сервера", async () => {
    denyEverything("grant");
    server.use(http.post("*/admin/roles", () => denial("grant")));
    renderApp("/admin/roles?role=new&panel=open&tab=role");
    const panel = await panelEl();
    fireEvent.change(await within(panel).findByLabelText("Название"), {
      target: { value: "Новая" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Создать роль" }));
    expect(await within(panel).findByText(GRANT_DENIED)).toBeVisible();
  });
});
