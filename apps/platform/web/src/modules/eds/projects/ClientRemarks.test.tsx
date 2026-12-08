import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { chooseOption } from "../../../test/fields";
import { readProjects } from "../../../mocks/fixtures/projects";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;

async function documents(user: string, n: number) {
  signIn(user);
  renderAt(PR(n));
  return await screen.findByRole("region", { name: "Документы проекта" });
}

async function source(form: HTMLElement, person = "Ш. Юсупов") {
  await chooseOption(within(form).getByLabelText("Как клиент сообщил"), "почта");
  fireEvent.change(within(form).getByLabelText("Кто со стороны клиента"), {
    target: { value: person },
  });
}

/** КЛИЕНТ-ЗАМЕЧАНИЯ: замечания и отказ от продления клиента без Кабинета записывает сотрудник со слов. */
describe("Проект: договор со слов клиента", () => {
  it("замечания: пустая форма называет, чего не хватает; запись — с каналом, лицом и именем сотрудника", async () => {
    const panel = await documents("accountant@demo.example", 105);
    await waitFor(() => {
      expect(
        within(panel).queryByRole("button", { name: "Записать замечания клиента" }),
      ).not.toBeNull();
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Записать замечания клиента" }));
    const form = await within(panel).findByRole("form", {
      name: "Замечания клиента к договору, со слов",
    });

    fireEvent.click(within(form).getByRole("button", { name: "Записать замечания" }));
    expect(await within(form).findByText("Укажите, как клиент сообщил")).toBeVisible();
    expect(within(form).getByText("Запишите замечания словами.")).toBeVisible();

    await source(form);
    fireEvent.change(within(form).getByLabelText("Замечания клиента"), {
      target: { value: "Предоплата не больше 30 %" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Записать замечания" }));

    const block = await within(panel).findByTestId("contract-remark");
    expect(within(block).getByText("Предоплата не больше 30 %")).toBeVisible();
    expect(within(block).getByTestId("remark-on-behalf")).toHaveTextContent("Отмечено сотрудником");
    expect(within(block).getByTestId("remark-on-behalf")).toHaveTextContent("Ш. Юсупов");
    // пока замечания на согласовании, записать ещё одни нельзя
    expect(within(panel).queryByRole("button", { name: "Записать замечания клиента" })).toBeNull();
    expect(readProjects().find((p) => p.id === 105)?.contract?.remark_on_behalf?.person).toBe(
      "Ш. Юсупов",
    );
  });

  it("замечания со своей редакцией клиента уходят файлом", async () => {
    const panel = await documents("accountant@demo.example", 105);
    await waitFor(() => {
      expect(
        within(panel).queryByRole("button", { name: "Записать замечания клиента" }),
      ).not.toBeNull();
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Записать замечания клиента" }));
    const form = await within(panel).findByRole("form", {
      name: "Замечания клиента к договору, со слов",
    });
    await source(form);
    fireEvent.change(within(form).getByLabelText("Замечания клиента"), {
      target: { value: "Редакция во вложении" },
    });
    fireEvent.change(within(form).getByLabelText("Своя редакция клиента"), {
      target: {
        files: [new File(["PK"], "client.docx", { type: "application/octet-stream" })],
      },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Записать замечания" }));

    const block = await within(panel).findByTestId("contract-remark");
    expect(block).toHaveTextContent("client.docx");
  });

  it("менеджеру без полного доступа к проектам кнопки нет", async () => {
    const panel = await documents("engineer@demo.example", 105);
    await within(panel).findAllByText(/ДОГ-2026\/105/);
    expect(within(panel).queryByRole("button", { name: "Записать замечания клиента" })).toBeNull();
  });

  it("отказ клиента от продления: форма, запись с пометкой «Отмечено сотрудником» и возврат продления", async () => {
    const panel = await documents("accountant@demo.example", 97);
    const term = await within(panel).findByTestId("contract-term");
    fireEvent.click(
      within(term).getByRole("button", { name: "Записать отказ клиента от продления" }),
    );
    const form = await within(term).findByRole("form", {
      name: "Отказ клиента от продления, со слов",
    });
    fireEvent.click(within(form).getByRole("button", { name: "Записать отказ" }));
    expect(await within(form).findByText("Укажите, как клиент сообщил")).toBeVisible();
    await source(form, "Каримов А.");
    fireEvent.click(within(form).getByRole("button", { name: "Записать отказ" }));

    const mark = await within(term).findByTestId("term-declined-on-behalf");
    expect(mark).toHaveTextContent("Каримов А.");
    expect(readProjects().find((p) => p.id === 97)?.contract?.term_declined_by).toBe("client");

    fireEvent.click(
      within(term).getByRole("button", { name: "Записать: клиент вернул продление" }),
    );
    const back = await within(term).findByRole("form", {
      name: "Клиент вернул продление, со слов",
    });
    await source(back, "Каримов А.");
    fireEvent.click(within(back).getByRole("button", { name: "Записать возврат" }));
    await waitFor(() => {
      expect(within(term).queryByTestId("term-declined-on-behalf")).toBeNull();
    });
    expect(readProjects().find((p) => p.id === 97)?.contract?.term_declined_by).toBeUndefined();
  });
});
