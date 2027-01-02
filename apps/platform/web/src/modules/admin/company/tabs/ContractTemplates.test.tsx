import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../../app/shell/panelsStore";
import { resetSampleMock, sampleRequests } from "../../../../mocks/adminCompany";
import { resetContractTemplates } from "../../../../mocks/contractTemplates";
import { resetCompanyMock } from "../../../../mocks/fixtures/company";
import { buildMe, endSession, readSession } from "../../../../mocks/mockSession";
import i18n from "../../../../shared/i18n";
import { renderApp, signInAs } from "../../../../test/renderApp";
import { rowActionItems } from "../../../../test/rowActions";
import { server } from "../../../../test/server";
import { setViewportWidth } from "../../../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  resetCompanyMock();
  resetContractTemplates();
  resetSampleMock();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  endSession();
});

async function rowOf(name: string): Promise<HTMLElement> {
  const table = await screen.findByRole("table", { name: "Шаблоны договоров" });
  return within(table).getByRole("row", { name: new RegExp(name) });
}

function openMenu(row: HTMLElement, name: string): void {
  fireEvent.click(within(row).getByRole("button", { name: new RegExp(`Действия.*${name}`) }));
}

describe("Документы · Шаблоны · Договоры (ДОК-10)", () => {
  it("нажатие на строку и пункт «Открыть» показывают образец в окне; «Скачать Word» остаётся в меню", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/templates?tab=contracts");
    const row = await rowOf("Договор с клиентом · поставка");
    fireEvent.click(row);
    const dialog = await screen.findByRole("dialog", {
      name: /Образец: Договор с клиентом · поставка, ред\. 3/,
    });
    expect(within(dialog).getByRole("radio", { name: /^UZ/ })).toBeInTheDocument();
  });

  it("пункт «Открыть» стоит первым в меню строки и открывает образец; «Скачать Word» остаётся", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/templates?tab=contracts");
    await rowOf("Договор с клиентом · поставка");
    const items = await rowActionItems("Договор с клиентом · поставка");
    expect(items[0]).toBe("Открыть");
    expect(items).toContain("Скачать Word");
    fireEvent.click(await screen.findByRole("menuitem", { name: "Открыть" }));
    expect(
      await screen.findByRole("dialog", { name: /Образец: Договор с клиентом · поставка/ }),
    ).toBeInTheDocument();
  });

  it("список: статус, редакция, кто утвердил, и пометка, что неутверждённый в проекте не предлагается", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/templates?tab=contracts");
    const approved = await rowOf("Договор с клиентом · поставка");
    expect(within(approved).getByText("Утверждён")).toBeInTheDocument();
    expect(approved).toHaveTextContent("ред. 3");
    expect(approved).toHaveTextContent("утвердил А. Юсупов");
    expect(await rowOf("Договор с клиентом · услуги")).toHaveTextContent("На утверждении");
    const draft = await rowOf("Договор с партнёром · услуги");
    expect(draft).toHaveTextContent("Черновик");
    expect(draft).toHaveTextContent("в проекте не предлагается");
  });

  it("владелец без возможности «решать» не видит «Утвердить»; строка ведёт выдать её себе", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/templates?tab=contracts");
    await rowOf("Договор с клиентом · услуги");
    const items = await rowActionItems("Договор с клиентом · услуги");
    expect(items).not.toContain("Утвердить");
    expect(items).not.toContain("Вернуть в черновик");
    const line = screen.getByTestId("approve-who");
    expect(line).toHaveTextContent("«Шаблоны договоров: решать»");
    expect(within(line).getByRole("link", { name: /Вы можете выдать её себе/ })).toHaveAttribute(
      "href",
      "/admin/org/u-demo-admin",
    );
  });

  it("директор без зоны «Право» не видит «Утвердить»", async () => {
    signInAs("director@demo.example");
    renderApp("/admin/templates?tab=contracts");
    await rowOf("Договор с клиентом · услуги");
    // ШАБЛ-1: скачать шаблон может любой, кто его видит; «Утвердить» и «Вернуть» — только «Право»
    const items = await rowActionItems("Договор с клиентом · услуги");
    expect(items).toContain("Скачать Word");
    expect(items).not.toContain("Утвердить");
    expect(items).not.toContain("Вернуть в черновик");
    await waitFor(() => {
      // в демо «Право» пока никому не выдано: строка говорит это и куда идти
      expect(screen.getByTestId("approve-who")).toHaveTextContent("не может никто");
    });
  });

  it("«Новая редакция» делает черновик; «На утверждение» отправляет его юристу", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/templates?tab=contracts");
    const row = await rowOf("Договор с клиентом · поставка");
    openMenu(row, "Договор с клиентом · поставка");
    fireEvent.click(await screen.findByRole("menuitem", { name: "Новая редакция" }));
    const table = await screen.findByRole("table", { name: "Шаблоны договоров" });
    await waitFor(() => {
      expect(within(table).getByText("ред. 4")).toBeInTheDocument();
    });
    const draft = within(table).getByText("ред. 4").closest("tr");
    expect(draft).not.toBeNull();
    expect(draft).toHaveTextContent("Черновик");
    openMenu(draft as HTMLElement, "Договор с клиентом · поставка");
    fireEvent.click(await screen.findByRole("menuitem", { name: "На утверждение" }));
    await waitFor(() => {
      expect(within(table).getAllByText("На утверждении").length).toBe(2);
    });
  });

  it("решающий без раздела Настроек читает образец в карточке решения (TEMPLATE-SAMPLE-1)", async () => {
    signInAs("lawyer@demo.example");
    renderApp("/eds/contract-templates");
    fireEvent.click(await rowOf("Договор с клиентом · услуги"));
    const card = await screen.findByRole("dialog", {
      name: /^Образец: Договор с клиентом · услуги, ред\. 1/,
    });
    expect(within(card).getByRole("button", { name: "Утвердить" })).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: "Отозвать с утверждения" })).toBeNull();
    await waitFor(() => {
      expect(sampleRequests).toEqual([{ template_id: 3, language: "ru" }]);
    });
  });

  it("без настроек и без решения карточка образца не просит: только файл Word", async () => {
    signInAs("manager@demo.example");
    renderApp("/eds/contract-templates");
    fireEvent.click(await rowOf("Договор с клиентом · услуги"));
    const card = await screen.findByRole("dialog", {
      name: /^Договор с клиентом · услуги, ред\. 1/,
    });
    expect(within(card).getByRole("button", { name: "Скачать Word" })).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: /PDF/ })).toBeNull();
    expect(sampleRequests).toEqual([]);
  });

  it("юрист без раздела Настроек утверждает на странице «Документы · Шаблоны · Договоры»", async () => {
    signInAs("lawyer@demo.example");
    renderApp("/eds/contract-templates");
    const row = await rowOf("Договор с клиентом · услуги");
    openMenu(row, "Договор с клиентом · услуги");
    fireEvent.click(await screen.findByRole("menuitem", { name: "Утвердить" }));
    await waitFor(async () => {
      expect(
        within(await rowOf("Договор с клиентом · услуги")).getByText("Утверждён"),
      ).toBeInTheDocument();
    });
  });

  it("базовый документ: пометка в списке; в черновике её ставят и снимают, у закреплённого — нет (ОСН-1)", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/templates?tab=contracts");
    const marked = await rowOf("Договор с партнёром · поставка");
    expect(marked).toHaveTextContent("Базовый документ: Договор о партнёрстве");
    openMenu(marked, "Договор с партнёром · поставка");
    expect(screen.queryByRole("menuitem", { name: "Базовый документ" })).toBeNull();

    const draft = await rowOf("Договор с партнёром · услуги");
    expect(draft).not.toHaveTextContent("Базовый документ:");
    openMenu(draft, "Договор с партнёром · услуги");
    fireEvent.click(await screen.findByRole("menuitem", { name: "Базовый документ" }));
    const dialog = await screen.findByRole("dialog", {
      name: /Базовый документ: Договор с партнёром · услуги/,
    });
    fireEvent.mouseDown(within(dialog).getByRole("combobox"));
    fireEvent.click(await screen.findByTitle("Соглашение о неразглашении"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Сохранить" }));
    await waitFor(async () => {
      expect(await rowOf("Договор с партнёром · услуги")).toHaveTextContent(
        "Базовый документ: Соглашение о неразглашении",
      );
    });
  });

  it("строка «Задач» открывает карточку в Настройках; «Утвердить» решает из неё (TEMPLATE-DOOR-1)", async () => {
    signInAs("lawyer@demo.example");
    const { router } = renderApp("/admin/templates?tab=contracts&template=3");
    const card = await screen.findByRole("dialog", {
      name: /^Образец: Договор с клиентом · услуги, ред\. 1/,
    });
    fireEvent.click(within(card).getByRole("button", { name: "Утвердить" }));
    await waitFor(() => {
      expect(within(card).getByText("Утверждён")).toBeInTheDocument();
    });
    expect(within(card).queryByRole("button", { name: "Утвердить" })).toBeNull();
    const close = card.querySelector(".ant-drawer-close");
    expect(close).not.toBeNull();
    fireEvent.click(close as Element);
    await waitFor(() => {
      expect(router.state.location.search).toBe("?tab=contracts");
    });
  });

  it("у юриста на странице только те вкладки, чьи данные сервер ему отдаст", async () => {
    signInAs("lawyer@demo.example");
    renderApp("/admin/templates");
    await rowOf("Договор с клиентом · услуги");
    const tabs = screen.getAllByRole("tab").map((tab) => tab.textContent);
    expect(tabs).toContain("Договоры");
    expect(tabs).not.toContain("Документы");
    expect(tabs).not.toContain("Письма клиентам");
    expect(tabs).not.toContain("Подпись писем");
    expect(screen.queryByText("Только просмотр")).toBeNull();
  });

  it("без обеих возможностей — «Нет доступа» с тем, кто может", async () => {
    signInAs("supply@demo.example");
    const session = readSession();
    const me = session ? buildMe(session) : undefined;
    if (!me) throw new Error("нет демо-сессии");
    const resources = Object.fromEntries(
      Object.entries(me.resources).filter(([resource]) => resource !== "eds.projects"),
    );
    server.use(http.get("*/api/v1/me", () => HttpResponse.json({ ...me, resources })));
    renderApp("/admin/templates?tab=contracts");
    expect(await screen.findByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    expect(screen.queryByRole("table", { name: "Шаблоны договоров" })).toBeNull();
  });

  it("отправивший отзывает шаблон: строка меню и карточка (TEMPLATE-DOOR-1)", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/templates?tab=contracts");
    const row = await rowOf("Договор с клиентом · услуги");
    openMenu(row, "Договор с клиентом · услуги");
    fireEvent.click(await screen.findByRole("menuitem", { name: "Отозвать с утверждения" }));
    await waitFor(async () => {
      expect(await rowOf("Договор с клиентом · услуги")).toHaveTextContent("Черновик");
    });
    fireEvent.click(await rowOf("Договор с клиентом · услуги"));
    const card = await screen.findByRole("dialog", { name: /Договор с клиентом · услуги/ });
    expect(within(card).queryByRole("button", { name: "Отозвать с утверждения" })).toBeNull();
  });
});
