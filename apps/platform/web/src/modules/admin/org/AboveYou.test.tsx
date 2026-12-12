import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { readEmployees, writeEmployees } from "../../../mocks/fixtures/employees";
import { ROLE_ID, readRoles, writeRoles } from "../../../mocks/fixtures/roles";
import { endSession } from "../../../mocks/mockSession";
import { patchProfile } from "../../../mocks/profileStore";
import i18n from "../../../shared/i18n";
import { chooseOption } from "../../../test/fields";
import { renderApp, signInAs } from "../../../test/renderApp";
import { server } from "../../../test/server";
import { setViewportWidth } from "../../../test/viewport";

/**
 * Подсказки правила «не выше своего уровня» (ADR-0033 п. 6, ACCESS-GRANT-LIMIT-UI): сервер отдаёт `can_manage` у сотрудника и
 * `can_grant` у роли; экран затеняет недоступное с короткой причиной и не доходит до кода подтверждения. Без подсказки
 * (владелец, поле не пришло) всё доступно, как раньше.
 */
const REASON = "Доступ выше вашего";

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

const page = () => screen.findByTestId("cap-page");

function above(id: string) {
  writeEmployees(readEmployees().map((e) => (e.id === id ? { ...e, can_manage: false } : e)));
}

describe("карточка человека выше вашего уровня", () => {
  it("действия затенены с причиной рядом, запросов на запись нет", async () => {
    above("u-demo-supply");
    patchProfile("u-demo-supply", {
      deputy: { id: "u-demo-manager", date_from: "2026-12-01", date_to: "2026-12-30" },
    });
    let writes = 0;
    server.use(
      http.all("*/admin/users/*", ({ request }) => {
        if (request.method !== "GET") writes += 1;
        return undefined;
      }),
    );
    renderApp("/admin/org/u-demo-supply");
    const card = within(await page());

    for (const name of [
      "Изменить роли",
      "Изменить должность",
      "Сбросить пароль",
      "Сбросить второй фактор",
      "Отключить сотрудника",
      "Снять замещение",
    ]) {
      expect(await card.findByRole("button", { name })).toBeDisabled();
    }
    expect(card.getByRole("checkbox", { name: /Служебная учётная запись/ })).toBeDisabled();
    // причина одна на блок (действия, роли и должность, замещение); описывает затенённую кнопку
    expect(card.getAllByText(REASON)).toHaveLength(3);
    expect(card.getByRole("button", { name: "Сбросить пароль" })).toHaveAccessibleDescription(
      REASON,
    );
    fireEvent.click(card.getByRole("button", { name: "Сбросить пароль" }));
    expect(card.queryByRole("button", { name: "Выдать пароль" })).toBeNull();
    expect(writes).toBe(0);
  });

  it("человек ниже вашего уровня и подсказка без поля: всё доступно, причины нет", async () => {
    renderApp("/admin/org/u-demo-supply");
    const card = within(await page());
    expect(await card.findByRole("button", { name: "Изменить роли" })).toBeEnabled();
    expect(card.getByRole("button", { name: "Сбросить пароль" })).toBeEnabled();
    expect(card.queryByText(REASON)).toBeNull();
  });

  it("роли и список: подсказка переживает ответ на запись (поля в нём нет)", async () => {
    writeEmployees(
      readEmployees().map((e) => (e.id === "u-demo-manager" ? { ...e, can_manage: true } : e)),
    );
    renderApp("/admin/org/u-demo-manager");
    const card = within(await page());
    fireEvent.click(await card.findByRole("button", { name: "Изменить должность" }));
    await chooseOption(await card.findByLabelText("Должность"), "Инженер по проектам");
    fireEvent.click(card.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(readEmployees().find((e) => e.id === "u-demo-manager")?.position_code).toBe(
        "project_engineer",
      );
    });
    expect(await card.findByRole("button", { name: "Изменить роли" })).toBeEnabled();
  });
});

describe("форма выдачи ролей", () => {
  it("набор выше уровня затенён с причиной, остальные доступны; выданный можно снять", async () => {
    writeRoles(
      readRoles().map((r) =>
        r.id === ROLE_ID.DIRECTOR || r.id === ROLE_ID.MANAGER ? { ...r, can_grant: false } : r,
      ),
    );
    renderApp("/admin/org/u-demo-supply");
    const card = within(await page());
    fireEvent.click(await card.findByRole("button", { name: "Изменить роли" }));

    const director = await card.findByRole("checkbox", { name: /^Директор/ });
    expect(director).toBeDisabled();
    expect(within(director.closest("li") as HTMLElement).getByText(REASON)).toBeVisible();
    expect(card.getByRole("checkbox", { name: /^Бухгалтер/ })).toBeEnabled();
    // у человека нет роли «Менеджер»: выше уровня — затенена; роль «Снабженец» у него есть — снять можно
    expect(card.getByRole("checkbox", { name: /^Менеджер(?!-)/ })).toBeDisabled();
    expect(card.getByRole("checkbox", { name: /^Снабженец/ })).toBeChecked();
    expect(card.getByRole("checkbox", { name: /^Снабженец/ })).toBeEnabled();
  });

  it("выданный набор выше уровня не блокируется: его можно снять", async () => {
    writeRoles(readRoles().map((r) => (r.id === ROLE_ID.SUPPLY ? { ...r, can_grant: false } : r)));
    renderApp("/admin/org/u-demo-supply");
    const card = within(await page());
    fireEvent.click(await card.findByRole("button", { name: "Изменить роли" }));
    expect(await card.findByRole("checkbox", { name: /^Снабженец/ })).toBeEnabled();
  });
});

describe("отключённый сотрудник", () => {
  it("роли меняются на карточке без включения", async () => {
    renderApp("/admin/org/u-demo-disabled");
    const card = within(await page());
    fireEvent.click(await card.findByRole("button", { name: "Изменить роли" }));
    fireEvent.click(await card.findByRole("checkbox", { name: /^Бухгалтер/ }));
    fireEvent.click(card.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(readEmployees().find((e) => e.id === "u-demo-disabled")).toMatchObject({
        status: "disabled",
        role_ids: expect.arrayContaining([ROLE_ID.ACCOUNTANT]) as string[],
      });
    });
  });
});

describe("удаление набора, выданного сотрудникам", () => {
  it("сообщение называет, у кого набор выдан, ссылками на карточки", async () => {
    renderApp(`/admin/roles?role=${ROLE_ID.SUPPLY}&panel=open&tab=role`);
    const panel = await waitFor(() => {
      const element = document.getElementById("pf-context-panel");
      if (!element) throw new Error("панель ещё не появилась");
      return element;
    });
    expect(
      await within(panel).findByText(/Удалить нельзя: роль выдана сотрудникам \(2\)/),
    ).toBeVisible();
    const holders = await within(panel).findAllByRole("link", { name: /Демо/ });
    expect(holders).toHaveLength(2);
    for (const link of holders) {
      expect(link.getAttribute("href")).toMatch(/^\/admin\/org\/u-demo-/);
    }
  });

  it("в панели роли нет пустой информационной полосы над ошибкой", async () => {
    server.use(
      http.post("*/admin/roles", () =>
        HttpResponse.json(
          {
            code: "FORBIDDEN",
            message: "grant",
            source: "crm",
            details: { reason: "grant_exceeds_own", kind: "grant", sections: ["owner"] },
          },
          { status: 403 },
        ),
      ),
    );
    renderApp("/admin/roles?role=new&panel=open&tab=role");
    const panel = await waitFor(() => {
      const element = document.getElementById("pf-context-panel");
      if (!element) throw new Error("панель ещё не появилась");
      return element;
    });
    fireEvent.change(await within(panel).findByLabelText("Название"), { target: { value: "Н" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Создать роль" }));
    await within(panel).findByRole("alert");
    for (const alert of panel.querySelectorAll(".ant-alert")) {
      expect(alert.textContent.trim()).not.toBe("");
    }
  });
});
