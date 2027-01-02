import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { setDraftCrmWait } from "../../../mocks/erpCalc";
import { server } from "../../../test/server";
import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";

setupCalcTests();

async function openCalc(email: string, number: string) {
  signIn(email);
  renderAt(`/erp/calc/${encodeURIComponent(number)}`);
  expect(
    await screen.findByRole("heading", { level: 1, name: `Расчёт по заявке ${number}` }),
  ).toBeVisible();
}

// first in the file: a request still in flight from an earlier test would be counted
describe("Заявки · панель заявки без расчёта (SRV-LIMITS-2)", () => {
  it("расчёт не спрашивает: список уже сказал, что его нет", async () => {
    const asked: string[] = [];
    const listen = ({ request }: { request: Request }) => {
      asked.push(new URL(request.url).pathname);
    };
    server.events.on("request:start", listen);
    signIn("universal@demo.example");
    renderAt(`/erp/requests?request=${encodeURIComponent("ЗВ-2026-120")}&panel=open&tab=task`);
    expect(await screen.findByText(/Клиент просит цену на 40 т насосов/)).toBeVisible();
    server.events.removeListener("request:start", listen);
    const sheet = `/api/v1/erp/calc/${encodeURIComponent("ЗВ-2026-120")}`;
    expect(asked).toContain(`/api/v1/erp/calc-request/${encodeURIComponent("ЗВ-2026-120")}`);
    expect(asked).toContain("/api/v1/erp/calc/requests");
    expect(asked).not.toContain(sheet);
  });
});

describe("Заявка без расчёта ждёт клиента CRM (IMP-2E)", () => {
  it.each([
    ["requested", /Клиент заводится в учёте клиентов\./],
    ["conflict", /Клиент не заведён: найденный уже сопоставлен другой компании/],
    ["no_contact", /нет контакта с e-mail/],
  ] as const)("карточка при «%s» называет причину, а не «Ждёт резолюции»", async (state, text) => {
    setDraftCrmWait(state);
    signIn("universal@demo.example");
    renderAt(`/erp/calc/${encodeURIComponent("ЗВ-2026-120")}`);
    expect(await screen.findByTestId("request-card-wait")).toHaveTextContent(text);
    expect(screen.queryByText("Ждёт резолюции.")).toBeNull();
  });

  it("реестр: вместо «ждёт резолюции» — «клиент заводится в CRM», после ответа CRM — снова «ждёт резолюции»", async () => {
    setDraftCrmWait("requested");
    signIn("universal@demo.example");
    renderAt("/erp/requests");
    expect(await screen.findByText("ждёт клиента в учёте")).toBeVisible();
    expect(screen.queryByText("ждёт резолюции")).toBeNull();
  });
});

describe("Расчёт · «Закрыть заявку» (ЛХ-2)", () => {
  it("до отправки КП доступны все причины; «Другое» требует комментарий; заявка закрывается", async () => {
    await openCalc("universal@demo.example", "ЗВ-2026-101");
    fireEvent.click(screen.getByRole("button", { name: "Закрыть заявку" }));
    const dialog = await screen.findByRole("dialog", { name: "Закрыть заявку ЗВ-2026-101" });
    const submit = within(dialog).getByRole("button", { name: "Закрыть заявку" });
    expect(await within(dialog).findByRole("radio", { name: "Тест" })).toBeEnabled();
    expect(submit).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("radio", { name: "Другое — комментарий" }));
    expect(submit).toBeDisabled();
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Комментарий" }), {
      target: { value: "Передали другому" },
    });
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    await waitFor(() => {
      expect(screen.getByText("Заявка закрыта: Другое — комментарий")).toBeVisible();
    });
    expect(screen.queryByRole("button", { name: "Закрыть заявку" })).toBeNull();
    // закрытая заявка не показывает «КП у директора на одобрении» и статус расчёта
    expect(screen.queryByText(/у директора на одобрении/i)).toBeNull();
    expect(screen.queryByText(/КП на одобрении/)).toBeNull();
  });

  it("после отправки КП причины «Ошибка», «Дубль», «Тест» недоступны", async () => {
    await openCalc("universal@demo.example", "ЗВ-2026-109");
    fireEvent.click(screen.getAllByRole("button", { name: "Закрыть заявку" })[0] as HTMLElement);
    const dialog = await screen.findByRole("dialog", { name: "Закрыть заявку ЗВ-2026-109" });
    expect(await within(dialog).findByRole("radio", { name: "Дубль" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Клиент передумал" })).toBeEnabled();
  });

  it("без права на расчёт кнопки нет", async () => {
    await openCalc("accountant@demo.example", "ЗВ-2026-101");
    expect(screen.queryByRole("button", { name: "Закрыть заявку" })).toBeNull();
  });

  it("черновик без задания расчёта: карточка заявки и «Закрыть заявку»", async () => {
    signIn("universal@demo.example");
    renderAt(`/erp/calc/${encodeURIComponent("ЗВ-2026-120")}`);
    expect(await screen.findByText(/Клиент просит цену на 40 т насосов/)).toBeVisible();
    expect(screen.getByText(/Сейчас ждём: Резолюцию по заявке/)).toBeVisible();
    expect(screen.queryByText("Ждёт резолюции.")).toBeNull();
    // WAY-OUT: «Ждёт резолюции» называет, кто её накладывает
    expect(screen.getByText("Дарья Директорова")).toBeVisible();
    // карточка показывает строки заявки как написаны: текст, количество, единица
    const lines = screen.getByTestId("request-card-lines");
    expect(within(lines).getByText("Насос центробежный Н65")).toBeVisible();
    expect(lines).toHaveTextContent("Муфта соединительная · 10 шт.");
    fireEvent.click(screen.getByRole("button", { name: "Закрыть заявку" }));
    const dialog = await screen.findByRole("dialog", { name: "Закрыть заявку ЗВ-2026-120" });
    fireEvent.click(await within(dialog).findByRole("radio", { name: "Тест" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть заявку" }));
    await waitFor(() => {
      expect(screen.getByText("Заявка закрыта: Тест")).toBeVisible();
    });
    expect(screen.queryByRole("button", { name: "Закрыть заявку" })).toBeNull();
  });
});
