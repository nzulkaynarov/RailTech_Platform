import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../../app/shell/panelsStore";
import { resetContractTemplates } from "../../../../mocks/contractTemplates";
import { resetCompanyMock } from "../../../../mocks/fixtures/company";
import { endSession } from "../../../../mocks/mockSession";
import i18n from "../../../../shared/i18n";
import { renderApp, signInAs } from "../../../../test/renderApp";
import { rowActionItems } from "../../../../test/rowActions";
import { setViewportWidth } from "../../../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  resetCompanyMock();
  resetContractTemplates();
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

  it("юрист без раздела Настроек: строка и название не открывают образец, пункта «Открыть» нет, ошибки нет", async () => {
    signInAs("lawyer@demo.example");
    renderApp("/eds/contract-templates");
    const row = await rowOf("Договор с клиентом · поставка");
    expect(within(row).queryByRole("button", { name: "Договор с клиентом · поставка" })).toBeNull();
    fireEvent.click(row);
    expect(screen.queryByRole("dialog", { name: /Образец:/ })).toBeNull();
    const items = await rowActionItems("Договор с клиентом · поставка");
    expect(items).not.toContain("Открыть");
    expect(items).toContain("Скачать Word");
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
});
