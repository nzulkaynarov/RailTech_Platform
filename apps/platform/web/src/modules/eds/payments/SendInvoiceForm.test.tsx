import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { sentInvoices } from "../../../mocks/edsPayments";
import { confirmSend } from "../../../test/confirmDialog";
import { panelEl, renderAt, setupPaymentTests, signIn } from "../../../test/paymentsKit";
import { server } from "../../../test/server";

setupPaymentTests();

/** Выставленный счёт мока «Ждут оплаты». */
const ISSUED = "СЧ-2026/142";

async function openIssued(user = "accountant@demo.example") {
  signIn(user);
  renderAt("/eds/payments");
  fireEvent.click(
    await screen.findByRole("link", { name: `Показать счёт ${ISSUED} в боковом окне` }),
  );
  return panelEl();
}

describe("Счёт: отправка клиенту только из окна «Отправка» (OUTBOX)", () => {
  it("«Отправить клиенту» открывает окно: кому, как, от кого, ответ, язык, файл; до «Отправить» ничего не уходит", async () => {
    const panel = await openIssued();

    fireEvent.click(await within(panel).findByRole("button", { name: "Отправить клиенту" }));
    await screen.findByText("Азамат Тестов"); // окно сначала грузится, затем заменяется готовым
    const dialog = await screen.findByRole("dialog", { name: `Отправить счёт ${ISSUED} клиенту?` });

    expect(within(dialog).getByText("Азамат Тестов")).toBeInTheDocument();
    expect(within(dialog).getByText("Почта, Кабинет")).toBeInTheDocument();
    expect(within(dialog).getByText("Демо Бухгалтеров")).toBeInTheDocument();
    expect(
      within(dialog).getByText("manager@demo.example, входящий ящик компании"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("Русский")).toBeInTheDocument();
    expect(sentInvoices).toEqual([]);

    fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(sentInvoices).toEqual([]);
  });

  it("«Отправить» в окне отправляет счёт с подписью окна", async () => {
    const panel = await openIssued();

    fireEvent.click(await within(panel).findByRole("button", { name: "Отправить клиенту" }));
    await screen.findByRole("dialog", { name: `Отправить счёт ${ISSUED} клиенту?` });
    await screen.findByText("Азамат Тестов");
    await confirmSend();

    expect(
      (await screen.findAllByText(`Счёт ${ISSUED} отправлен клиенту.`)).length,
    ).toBeGreaterThan(0);
    expect(sentInvoices).toHaveLength(1);
  });

  it("получатели изменились, пока окно было открыто: сервер отказал — сказано словами, счёт не ушёл", async () => {
    const panel = await openIssued();
    server.use(
      http.post("*/eds/payments/:id/send", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Получатели или каналы изменились: откройте окно «Отправка» заново.",
            source: "erp",
            details: { backend_status: 409, reason: "send_window_stale" },
          },
          { status: 409 },
        ),
      ),
    );

    fireEvent.click(await within(panel).findByRole("button", { name: "Отправить клиенту" }));
    await screen.findByText("Азамат Тестов");
    await confirmSend();

    expect(
      await screen.findAllByText(
        "Получатели или каналы изменились: откройте окно отправки заново.",
      ),
    ).not.toHaveLength(0);
    expect(sentInvoices).toEqual([]);
  });

  it("нет получателей: «Отправить» недоступна, сказано, что отправлять некому", async () => {
    const panel = await openIssued();
    server.use(
      http.get("*/eds/payments/:id/send-window", () =>
        HttpResponse.json({
          kind: "invoice",
          number: ISSUED,
          title: "Счёт",
          recipients: [],
          channels: [],
          reaches_nobody: true,
          from_name: "",
          reply_to: [],
          reply_to_company_mailbox: true,
          language: "ru",
          attachment_pdf: true,
          token: "t-12345678",
        }),
      ),
    );

    fireEvent.click(await within(panel).findByRole("button", { name: "Отправить клиенту" }));
    await screen.findByText("Получателей нет: отправлять некому.");
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Отправить" })).toBeDisabled();
  });
});
