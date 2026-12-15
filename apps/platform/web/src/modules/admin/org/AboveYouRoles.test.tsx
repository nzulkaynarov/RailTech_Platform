import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { ROLE_ID, readRoles, writeRoles } from "../../../mocks/fixtures/roles";
import { endSession } from "../../../mocks/mockSession";
import i18n from "../../../shared/i18n";
import { renderApp, signInAs } from "../../../test/renderApp";
import { server } from "../../../test/server";
import { setViewportWidth } from "../../../test/viewport";
import { RoleMatrix, type MatrixColumn } from "../roles/RoleMatrix";

/**
 * ACCESS-GRANT-LIMIT-UI-2: подсказки правила «не выше своего уровня» на списке сотрудников, экране «Роли и права» и в форме
 * ролей после отказа. Владелец платформы (подсказок нет) видит всё доступным.
 */
const REASON = "Доступ выше вашего";
const HOLDER_REASON = "Эту роль держит сотрудник с доступом выше вашего: менять её нельзя.";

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

const panel = () =>
  waitFor(() => {
    const element = document.getElementById("pf-context-panel");
    if (!element) throw new Error("панель ещё не появилась");
    return element;
  });

describe("список сотрудников", () => {
  it("у строки выше уровня одна пометка, у остальных её нет", async () => {
    window.localStorage.setItem(
      "rt-pf-mock-limits",
      JSON.stringify({ cannotManage: ["u-demo-director"], cannotGrant: [] }),
    );
    renderApp("/admin/org");
    await screen.findByText("Сотрудников: 11");
    const link = screen.getByText("Демо Директоров").closest("a") as HTMLElement;
    expect(link.getAttribute("href")).toContain("u-demo-director");
    const row = link.closest("tr") as HTMLElement;
    expect(within(row).getAllByText(REASON)).toHaveLength(1);
    expect(screen.getAllByText(REASON)).toHaveLength(1);
  });

  it("у владельца (подсказок нет) пометок нет", async () => {
    renderApp("/admin/org");
    await screen.findAllByRole("row");
    expect(screen.queryByText(REASON)).toBeNull();
  });
});

describe("«Роли и права»: набор, который держит человек выше уровня", () => {
  const roleUrl = `/admin/roles?role=${ROLE_ID.SUPPLY}&panel=open&tab=role`;

  it("название, описание, уровни и «Сохранить роль» затенены до нажатия, причина — словами отказа сервера", async () => {
    writeRoles(readRoles().map((r) => (r.id === ROLE_ID.SUPPLY ? { ...r, can_edit: false } : r)));
    renderApp(roleUrl);
    const side = within(await panel());
    expect(await side.findByLabelText("Название")).toBeDisabled();
    expect(side.getByLabelText(/^Описание/)).toBeDisabled();
    expect(side.getByRole("button", { name: "Сохранить роль" })).toBeDisabled();
    expect(side.getByText(HOLDER_REASON)).toBeVisible();
    const levels = screen.getAllByRole("combobox", { name: /Снабженец/ });
    expect(levels.length).toBeGreaterThan(0);
    for (const level of levels) expect(level).toBeDisabled();
    // удаление не затенено правилом уровня: набор без держателей никому ничего не меняет
    expect(side.getByRole("button", { name: "Удалить роль" })).toBeInTheDocument();
  });

  /** Читающий — не владелец: роли «Администратор» нет, уровень только «полный» по администрированию */
  const asNonOwner = async () => {
    const real = (await (await fetch("http://localhost/api/v1/me")).json()) as {
      roles: { code?: string }[];
    };
    server.use(
      http.get("*/me", () =>
        HttpResponse.json({
          ...real,
          roles: real.roles.filter((r) => r.code !== "ADMIN"),
          is_owner: false,
          resources: { admin: "full" },
        }),
      ),
    );
  };
  const levelOptions = async () => {
    const select = screen.getAllByRole("combobox", { name: /Снабженец/ })[0] as HTMLElement;
    fireEvent.mouseDown(select);
    await screen.findAllByRole("option", { hidden: true });
    return Array.from(document.querySelectorAll(".ant-select-item-option"));
  };

  it("у невладельца значения выше его уровня затенены", async () => {
    await asNonOwner();
    renderApp(roleUrl);
    await panel();
    await screen.findByLabelText("Название");
    const items = await levelOptions();
    expect(items.some((o) => o.classList.contains("ant-select-item-option-disabled"))).toBe(true);
  });

  it("у владельца значений выше уровня нет: ничего не затенено", async () => {
    renderApp(roleUrl);
    await panel();
    await screen.findByLabelText("Название");
    const items = await levelOptions();
    expect(items.length).toBeGreaterThan(0);
    expect(document.querySelector(".ant-select-item-option-disabled")).toBeNull();
  });

  it("набор выше уровня читающего (без держателей выше): затенён, причина — текст отказа выдачи", async () => {
    await asNonOwner();
    writeRoles(
      readRoles().map((r) =>
        r.id === ROLE_ID.SUPPLY
          ? { ...r, can_edit: false, access: { ...r.access, "crm.leads": "full" } }
          : r,
      ),
    );
    renderApp(roleUrl);
    const side = within(await panel());
    expect(await side.findByLabelText("Название")).toBeDisabled();
    expect(side.getByRole("button", { name: "Сохранить роль" })).toBeDisabled();
    expect(side.getByText(/^Вы не можете выдать больше, чем имеете сами: /)).toBeVisible();
    expect(side.queryByText(HOLDER_REASON)).toBeNull();
  });

  it("у владельца (признака нет) ничего не затенено", async () => {
    renderApp(roleUrl);
    const side = within(await panel());
    expect(await side.findByLabelText("Название")).toBeEnabled();
    expect(side.getByLabelText(/^Описание/)).toBeEnabled();
    expect(side.queryByText(HOLDER_REASON)).toBeNull();
    expect(screen.getAllByRole("combobox", { name: /Снабженец/ })[0]).toBeEnabled();
  });
});

describe("выбор уровня в столбце набора", () => {
  const column: MatrixColumn = {
    id: "9",
    name: "Свой",
    system: false,
    access: { "crm.leads": "full" },
    restricted_fields: [],
  };
  const draft = {
    name: "Свой",
    description: "",
    access: { "crm.leads": "full" } as never,
    restricted_fields: [],
  };
  const open = (limit: Record<string, "read" | "full"> | null) => {
    render(
      <RoleMatrix
        columns={[column]}
        selectedId="9"
        onSelect={() => undefined}
        draft={draft}
        onDraft={() => undefined}
        limit={limit}
      />,
    );
    const select = screen.getAllByRole("combobox", { name: /Свой/ })[0] as HTMLElement;
    fireEvent.mouseDown(select);
    return select;
  };

  it("значение выше собственного уровня затенено, равное и ниже — доступно", async () => {
    open({ "dashboard.queue": "read" });
    // «Просмотр» выбираем в разделе, где у читающего read: полный выше — затенён
    await screen.findAllByRole("option", { hidden: true });
    const items = Array.from(document.querySelectorAll(".ant-select-item-option"));
    const state = (text: string) =>
      items
        .find((o) => o.textContent === text)
        ?.classList.contains("ant-select-item-option-disabled");
    expect(state("Полный доступ")).toBe(true);
    expect(state("Только чтение")).toBe(false);
  });

  it("у владельца (без ограничения) затенённых значений нет", async () => {
    open(null);
    await screen.findAllByRole("option", { hidden: true });
    expect(document.querySelector(".ant-select-item-option-disabled")).toBeNull();
  });
});

describe("шкала возможностей после отказа 403", () => {
  it("потолок перечитывается, запрещённый уровень снят с правок, текст отказа прежний", async () => {
    server.use(
      http.put("*/admin/users/:id/capabilities", () => {
        // пока человек нажимал «Сохранить», уровень стал недоступным
        window.localStorage.setItem(
          "rt-pf-mock-limits",
          JSON.stringify({ cannotManage: [], cannotGrant: [], capMax: { quote: "work" } }),
        );
        return HttpResponse.json(
          {
            code: "FORBIDDEN",
            message: "grant",
            source: "crm",
            details: { reason: "grant_exceeds_own", kind: "holder" },
          },
          { status: 403 },
        );
      }),
    );
    renderApp("/admin/org/u-demo-supply");
    const card = within(await screen.findByTestId("cap-page"));
    const quote = (await card.findByTestId("cap-rows")).querySelector(
      '[data-capability="quote"]',
    ) as HTMLElement;
    fireEvent.click(within(quote).getByRole("radio", { name: "Решать" }));
    await waitFor(() => {
      expect(card.getByRole("button", { name: "Сохранить" })).toBeEnabled();
    });
    fireEvent.click(card.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(within(quote).getByRole("radio", { name: "Решать" })).toBeDisabled();
    });
    expect(within(quote).getByRole("radio", { name: "Решать" })).not.toBeChecked();
    expect(within(quote).getByText(REASON)).toBeVisible();
  });
});

describe("карточка человека", () => {
  it("реестр подписей и зон не прочитан: пустой рамки между блоками нет", async () => {
    const real = (await (
      await fetch("http://localhost/api/v1/admin/users/u-demo-supply/capabilities")
    ).json()) as Record<string, unknown>;
    server.use(
      http.get("*/admin/users/:id/capabilities", () =>
        HttpResponse.json({
          ...real,
          signing_known: false,
          signing: [],
          zones_known: false,
          zones: [],
        }),
      ),
    );
    renderApp("/admin/org/u-demo-supply");
    const page = await screen.findByTestId("cap-page");
    await waitFor(() => {
      expect(page.querySelector(".pf-cap-side")).not.toBeNull();
    });
    for (const box of page.querySelectorAll(".pf-cap-side > .pf-cap-box")) {
      expect(box.textContent.trim()).not.toBe("");
    }
  });
});
