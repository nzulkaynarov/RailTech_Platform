import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import {
  findModal,
  modalClosed,
  renderAt,
  setupCatalogTests,
  signIn,
} from "../../../test/catalogKit";
import { findPartnerApplication } from "../../../mocks/erpPartnerApplications";
import { server } from "../../../test/server";
import { clickRowAction } from "./rowActionTest";

setupCatalogTests();

async function openApplications(email: string) {
  signIn(email);
  const view = renderAt("/crm/clients?view=waiting");
  expect(await screen.findByRole("heading", { level: 1, name: "Контрагенты" })).toBeVisible();
  // очередь «Ждут решения» открывается на ждущих; решённые заявки — под «Все заявки»
  fireEvent.click(await screen.findByRole("radio", { name: "Все заявки" }));
  expect(await screen.findByText("ООО «Сталь-Транс»")).toBeVisible();
  return view;
}

describe("Очередь заявок кандидатов в партнёры (PART-ONBOARD-2)", () => {
  it("заявка из карточки лида подписана источником «Лид» и номером лида (ЛП-1)", async () => {
    server.use(
      http.get("*/erp/catalog/partner-applications", () =>
        HttpResponse.json({
          pending_count: 1,
          items: [
            {
              id: "301",
              source: "lead",
              source_ref: "L-2041",
              status: "submitted",
              kind: "supplier",
              company_name: "ООО «Лид-Партнёр»",
              inn: "",
              contact_name: "Олим Лидов",
              email: "olim@lead-partner.example",
              phone: "",
              language: "ru",
              categories_description: "Крепёж",
              contract_number: "",
              contract_date: null,
              rejected_reason: "",
              created_at: "2026-11-25T09:30:00+05:00",
              reviewed_at: null,
              matching_company_id: null,
              matching_company_name: null,
              company_match_pending: null,
              invite_delivery: null,
              contract_approvers: [],
              contract_waiting_for: [],
              contract_votes: [],
              package: [],
              from_archive: false,
            },
          ],
        }),
      ),
    );
    signIn("supply@demo.example");
    renderAt("/crm/clients?view=waiting");
    const row = (await screen.findByText("ООО «Лид-Партнёр»")).closest("tr");
    if (!row) throw new Error("Row not found");
    expect(within(row).getByText("Лид")).toBeVisible();
  });

  it("INVITE-CONFIRM: приглашение кандидату уходит только после окна «Кому · Как · Что уйдёт»", async () => {
    const sent: unknown[] = [];
    server.use(
      http.get("*/erp/catalog/partner-applications", () =>
        HttpResponse.json({
          pending_count: 0,
          items: [
            {
              id: "311",
              source: "lead",
              source_ref: "",
              status: "contract_sent",
              kind: "supplier",
              company_name: "ООО «Без-Почты»",
              inn: "",
              contact_name: "Олим Безпочтов",
              email: "",
              phone: "",
              language: "ru",
              categories_description: "Крепёж",
              contract_number: "",
              contract_date: null,
              rejected_reason: "",
              created_at: "2026-11-25T09:30:00+05:00",
              reviewed_at: null,
              matching_company_id: null,
              matching_company_name: null,
              company_match_pending: null,
              invite_delivery: null,
              contract_approvers: [],
              contract_waiting_for: [],
              contract_votes: [],
              package: [],
              from_archive: false,
            },
          ],
        }),
      ),
      http.post("*/erp/catalog/partner-applications/311/invite", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({ invite_delivery: "queued" });
      }),
    );
    signIn("supply@demo.example");
    renderAt("/crm/clients?view=waiting");
    fireEvent.click(await screen.findByRole("radio", { name: "Все заявки" }));
    const row = (await screen.findByText("ООО «Без-Почты»")).closest("tr");
    if (!row) throw new Error("Row not found");
    await clickRowAction(row, "Пригласить в Кабинет");
    const form = await findModal(/Приглашение в Кабинет/);
    fireEvent.change(within(form).getByLabelText("Почта кандидата"), {
      target: { value: "kandidat@demo.example" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Далее" }));
    const confirm = await findModal("Отправить приглашение в Кабинет?");
    expect(within(confirm).getByText("kandidat@demo.example")).toBeInTheDocument();
    expect(sent).toHaveLength(0);
    fireEvent.click(within(confirm).getByRole("button", { name: "Отправить" }));
    await waitFor(() => {
      expect(sent).toEqual([{ email: "kandidat@demo.example" }]);
    });
  });

  it("отображает заявки со статусами, совпадением по ИНН и фильтрами", async () => {
    await openApplications("supply@demo.example");

    // Проверяем элементы таблицы
    expect(screen.getByText("ООО «Сталь-Транс»")).toBeVisible();
    expect(screen.getByText("ИНН: 7701999888")).toBeVisible();
    expect(screen.getByText("Совпадение в базе: АО «Южный Металл»")).toBeVisible();
    expect(screen.getByText("Сергей Кузнецов")).toBeVisible();
    expect(screen.getByText("kuznetsov@stal-trans.example")).toBeVisible();
    expect(screen.getAllByText("На рассмотрении")[0]).toBeVisible();

    // Вторая заявка
    const vostokRow = screen.getByText("ООО «Восток Снаб»").closest("tr");
    expect(vostokRow).not.toBeNull();
    if (!vostokRow) throw new Error("Row not found");
    expect(within(vostokRow).getByText("Договор отправлен")).toBeVisible();
    expect(within(vostokRow).getByText("№ ПД-2026/102")).toBeVisible();

    // Фильтр по статусу «Новые»
    fireEvent.click(screen.getByText("Новые", { selector: ".ant-segmented-item-label" }));
    await waitFor(() => {
      expect(screen.queryByText("ООО «Восток Снаб»")).toBeNull();
    });
    expect(screen.getByText("ООО «Сталь-Транс»")).toBeVisible();

    // Фильтр по «Все заявки»
    fireEvent.click(screen.getByText("Все заявки", { selector: ".ant-segmented-item-label" }));
    expect(await screen.findByText("ООО «Восток Снаб»")).toBeVisible();
  });

  it("после согласованной редакции кандидата в строке есть «Отправить договор» (ПК-1)", async () => {
    server.use(
      http.get("*/erp/catalog/partner-applications", () =>
        HttpResponse.json({
          pending_count: 1,
          items: [
            {
              id: "311",
              source: "public",
              status: "contract_sent",
              kind: "supplier",
              company_name: "ООО «Возврат-Партнёр»",
              inn: "",
              contact_name: "Олим",
              email: "o@vozvrat.example",
              phone: "",
              language: "ru",
              categories_description: "Крепёж",
              contract_number: "ПД-2026/311",
              contract_date: "2026-11-25",
              rejected_reason: "",
              created_at: "2026-11-25T09:30:00+05:00",
              reviewed_at: null,
              matching_company_id: null,
              matching_company_name: null,
              company_match_pending: null,
              invite_delivery: "sent",
              contract_source: "upload",
              contract_approval: "approved",
              contract_blocker: null,
              candidate_returned_at: "2026-11-26T09:00:00+05:00",
              contract_approvers: [],
              package: [],
              contract_waiting_for: [],
              contract_votes: [],
            },
          ],
        }),
      ),
    );
    signIn("supply@demo.example");
    renderAt("/crm/clients?view=waiting");
    fireEvent.click(await screen.findByRole("radio", { name: "Все заявки" }));
    const row = (await screen.findByText("ООО «Возврат-Партнёр»")).closest("tr");
    if (!row) throw new Error("Row not found");
    await clickRowAction(row, "Отправить договор");
    expect(await screen.findByRole("dialog", { name: /Отправка договора/ })).toBeVisible();
  });

  it("снабжение отправляет подготовленный договор кандидату", async () => {
    await openApplications("supply@demo.example");

    const sendRow = screen.getByText("ООО «Сталь-Транс»").closest("tr");
    if (!sendRow) throw new Error("Row not found");
    await clickRowAction(sendRow, "Отправить договор");
    const modal = await findModal(/Отправка договора/);

    // FX-1: совпадение по ИНН — вопрос сотруднику, без ответа договор не уходит
    const okBtn = within(modal).getByRole("button", { name: "Отправить договор" });
    expect(within(modal).getByText(/Это та же компания\?/)).toBeInTheDocument();
    expect(within(modal).queryByRole("radio", { name: /Создать новую/ })).toBeNull();
    // КОНТР-1б: совпадение по ИНН — «Привязать к найденной» выбрано заранее, кнопка не стоит серой без причины
    expect(
      within(modal).getByRole("radio", {
        name: /Привязать к найденной организации: АО «Южный Металл»/,
      }),
    ).toBeChecked();
    expect(okBtn).not.toBeDisabled();
    // ПД-1: номер и дата заданы при подготовке договора, здесь их не вводят
    expect(within(modal).queryByLabelText("Номер договора")).toBeNull();

    fireEvent.click(okBtn);
    await modalClosed(/Отправка договора/);

    expect(await screen.findAllByText("Ждём ответа кандидата")).not.toHaveLength(0);
  });

  async function openSendWindow(access: "company" | "card" | "closed", who = "supply") {
    const item = findPartnerApplication("101");
    if (!item) throw new Error("Seed application not found");
    item.company_access = access;
    item.matching_company_id = "1003";
    await openApplications(`${who}@demo.example`);

    const row = screen.getByText("ООО «Сталь-Транс»").closest("tr");
    if (!row) throw new Error("Row not found");
    await clickRowAction(row, "Отправить договор");
    return findModal(/Отправка договора/);
  }

  it.each([
    ["company", "дают в самой компании"],
    ["card", "человека добавляет наш сотрудник в карточке компании"],
  ] as const)("без письма заявителю (%s): окно называет, кто даёт доступ", async (access, who) => {
    const modal = await openSendWindow(access);

    const note = within(modal).getByText(/Письмо заявителю не отправится/);
    expect(note).toHaveTextContent(who);
    // WAY-OUT: a person is what is missing — the window says who adds one (this viewer may not)
    if (access === "card") {
      expect(
        await within(modal).findByText(/Добавить человека контрагента могут:/),
      ).toBeInTheDocument();
    } else {
      expect(within(modal).queryByText(/Добавить человека контрагента могут:/)).toBeNull();
    }
    expect(within(modal).queryByText(/письмо со входом в кабинет/)).toBeNull();
    // «в этой компании» — после вопроса, та ли это компания
    const question = within(modal).getByText(/Это та же компания\?/);
    expect(question.compareDocumentPosition(note)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(within(modal).getByRole("button", { name: "Отправить договор" })).toBeEnabled();
  });

  it("кто может добавить человека, получает ссылку на карточку компании", async () => {
    const modal = await openSendWindow("card", "director");

    expect(within(modal).getByRole("link", { name: "Добавить человека" })).toHaveAttribute(
      "href",
      expect.stringContaining("add=person"),
    );
  });

  it("компанию заявка не открывает: окно говорит это и не отправляет", async () => {
    const modal = await openSendWindow("closed");

    expect(within(modal).getByRole("alert")).toHaveTextContent("Эту компанию заявка не открывает");
    expect(within(modal).queryByText(/Договор уйдёт|Заявка перейдёт/)).toBeNull();
    expect(within(modal).getByRole("button", { name: "Отправить договор" })).toBeDisabled();
  });

  it("приглашение, которое сервер не примет, не предлагается: в строке причина и выход", async () => {
    const item = findPartnerApplication("102");
    if (!item) throw new Error("Seed application not found");
    item.email = "";
    item.company_access = "card";
    await openApplications("supply@demo.example");

    const row = screen.getByText("ООО «Восток Снаб»").closest("tr");
    if (!row) throw new Error("Row not found");
    expect(within(row).getByText(/Приглашение отсюда не отправить/)).toBeVisible();
    expect(within(row).queryByRole("button", { name: /Пригласить/ })).toBeNull();
    // и никакая другая строка не обещает приглашение позже
    expect(within(row).queryByText(/приглашение в Кабинет — позже/)).toBeNull();
  });

  it("согласованную кандидатом заявку одобряют без причины", async () => {
    await openApplications("supply@demo.example");

    expect(screen.getByText("Ожидает подписания")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Отметить: подписан" }));

    const modal = await findModal(/Договор подписан/);
    expect(within(modal).queryByLabelText(/Причина одобрения без согласия/)).toBeNull();

    fireEvent.change(within(modal).getByLabelText(/Номер договора/), {
      target: { value: "DOG-PART-FINAL" },
    });
    fireEvent.click(within(modal).getByRole("button", { name: "Отметить: подписан" }));
    await modalClosed(/Договор подписан/);

    expect(await screen.findByText("№ DOG-PART-FINAL")).toBeVisible();
    expect(await screen.findByText("Одобрена")).toBeVisible();
  });

  it("без согласия кандидата одобрить можно только с причиной", async () => {
    await openApplications("supply@demo.example");

    const vostokRow = screen.getByText("ООО «Восток Снаб»").closest("tr");
    if (!vostokRow) throw new Error("Row not found");
    expect(within(vostokRow).queryByRole("button", { name: "Отметить: подписан" })).toBeNull();
    await clickRowAction(vostokRow, "Отметить: подписан без согласия");

    const modal = await findModal(/Договор подписан/);
    const okBtn = within(modal).getByRole("button", {
      name: "Отметить: подписан",
    });
    expect(okBtn).toBeDisabled();

    fireEvent.change(within(modal).getByLabelText(/Причина одобрения без согласия/), {
      target: { value: "Договор подписан на бумаге" },
    });
    fireEvent.change(within(modal).getByLabelText("Заметка вместо скана"), {
      target: { value: "Подписан на встрече" },
    });
    expect(okBtn).not.toBeDisabled();

    fireEvent.click(okBtn);
    await modalClosed(/Договор подписан/);
    expect(await screen.findByText("Одобрена")).toBeVisible();
  });

  it("новую заявку нельзя одобрить, пока не отправлен договор", async () => {
    await openApplications("supply@demo.example");

    const newRow = screen.getByText("ООО «Сталь-Транс»").closest("tr");
    if (!newRow) throw new Error("Row not found");
    expect(
      within(newRow).queryByRole("button", { name: "Отметить: подписан без согласия" }),
    ).toBeNull();
    expect(within(newRow).queryByRole("button", { name: "Отметить: подписан" })).toBeNull();
  });

  it("сбой письма виден в строке, договор можно отправить снова", async () => {
    await openApplications("supply@demo.example");

    const vostokRow = screen.getByText("ООО «Восток Снаб»").closest("tr");
    if (!vostokRow) throw new Error("Row not found");
    expect(within(vostokRow).getByText("Письмо-приглашение не доставлено")).toBeVisible();
    expect(
      within(vostokRow).getByRole("button", { name: "Отправить договор снова" }),
    ).toBeVisible();
  });

  it("снабжение может отклонить заявку с указанием причины", async () => {
    await openApplications("supply@demo.example");

    const rejectRow = screen.getByText("ООО «Сталь-Транс»").closest("tr");
    if (!rejectRow) throw new Error("Row not found");
    await clickRowAction(rejectRow, "Отклонить");

    const modal = await findModal(/Отклонение заявки/);
    const okBtn = within(modal).getByRole("button", { name: "Отклонить заявку" });
    expect(okBtn).toBeDisabled();

    fireEvent.change(within(modal).getByLabelText(/Причина отклонения/), {
      target: { value: "Несоответствие профилю поставляемой продукции" },
    });
    expect(okBtn).not.toBeDisabled();

    fireEvent.click(okBtn);
    await modalClosed(/Отклонение заявки/);

    expect(await screen.findByText("Отклонена")).toBeVisible();
    expect(await screen.findByText("Несоответствие профилю поставляемой продукции")).toBeVisible();
  });

  it("сотрудник без прав не видит кнопок мутации", async () => {
    // Вход под бухгалтером (нет supply.manage / erp.stock write)
    signIn("accountant@demo.example");
    renderAt("/crm/clients?view=waiting");

    expect(await screen.findByRole("heading", { level: 1, name: "Контрагенты" })).toBeVisible();
    expect(await screen.findByText("ООО «Сталь-Транс»")).toBeVisible();

    // очередь заявок — своя секция «Ждут решения»; смену реквизитов бухгалтер решает, это её кнопки
    const queue = screen.getByRole("region", { name: "Заявки на подключение" });
    expect(within(queue).queryByRole("button", { name: "Отправить договор" })).toBeNull();
    expect(within(queue).queryByRole("button", { name: "Отметить: подписан" })).toBeNull();
    expect(within(queue).queryByRole("button", { name: "Отклонить" })).toBeNull();
  });
});
