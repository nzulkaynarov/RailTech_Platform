import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { renderAt, setupApprovalTests, signIn } from "../../../test/approvalsKit";
import { server } from "../../../test/server";

// «Отправить ещё раз» в «Отправленных» шлёт копию письма контрагенту: сначала окно, запрос — только после «Отправить».
setupApprovalTests();

const settle = () => new Promise((resolve) => setTimeout(resolve, 300));

async function openResend() {
  const calls: string[] = [];
  server.use(
    http.post("*/api/v1/mail/sent/:id/resend", ({ params }) => {
      calls.push(String(params["id"]));
      return HttpResponse.json({ code: "x", message: "x", source: "crm" }, { status: 500 });
    }),
  );
  signIn("registrar@demo.example");
  renderAt("/eds/mail?tab=sent");
  fireEvent.click(await screen.findByRole("button", { name: /Ответ на требование о пояснениях/ }));
  const drawer = await screen.findByRole("dialog", { name: /Ответ на требование/ });
  fireEvent.click(await within(drawer).findByRole("button", { name: "Отправить ещё раз" }));
  const title = await screen.findByText("Отправить письмо ещё раз?");
  const dialog = title.closest<HTMLElement>('[role="dialog"]');
  if (!dialog) throw new Error("нет окна");
  return { calls, dialog };
}

describe("Отправленные: «Отправить ещё раз»", () => {
  it("окно — кому, тема, вложения; запроса до «Отправить» нет", async () => {
    const { calls, dialog } = await openResend();
    expect(within(dialog).getByText("gni-mirabad@example.uz")).toBeInTheDocument();
    expect(within(dialog).getByText(/Ответ на требование о пояснениях/)).toBeInTheDocument();
    await waitFor(() => {
      expect(within(dialog).getByText("letter.pdf")).toBeInTheDocument();
    });
    await settle();
    expect(calls).toEqual([]);
    cleanup();
  });

  it("«Отмена» ничего не отправляет", async () => {
    const { calls, dialog } = await openResend();
    fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
    await settle();
    expect(calls).toEqual([]);
  });

  it("«Отправить» — один запрос на это письмо", async () => {
    const { calls, dialog } = await openResend();
    fireEvent.click(within(dialog).getByRole("button", { name: "Отправить" }));
    await waitFor(() => {
      expect(calls).toEqual(["41"]);
    });
  });

  it("не дошедший и уже отправленный ещё раз ответ: «Не дошло», «Отправлено ещё раз», кнопки нет", async () => {
    signIn("registrar@demo.example");
    renderAt("/eds/mail?tab=sent");
    const subject = await screen.findByRole("button", { name: "Ответ на ваш запрос" });
    const row = subject.closest<HTMLElement>("tr");
    if (!row) throw new Error("нет строки");
    expect(within(row).getByText("Не дошло")).toBeInTheDocument();
    expect(within(row).getByText("Отправлено ещё раз")).toBeInTheDocument();
    fireEvent.click(subject);
    const drawer = await screen.findByRole("dialog", { name: /Ответ на ваш запрос/ });
    expect(within(drawer).getByText("Не дошло: такого ящика нет")).toBeInTheDocument();
    expect(within(drawer).queryByRole("button", { name: "Отправить ещё раз" })).toBeNull();
  });
});
