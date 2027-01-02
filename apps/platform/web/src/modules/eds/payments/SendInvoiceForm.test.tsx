import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { sentInvoices } from "../../../mocks/edsPayments";
import { findInvoice } from "../../../mocks/fixtures/payments";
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
      (await screen.findAllByText(`Счёт ${ISSUED} поставлен в отправку клиенту.`)).length,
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

    const changed = await screen.findByRole("dialog", { name: "Документ изменился" });
    expect(within(changed).getByText(/Этим нажатием ничего не отправлено/)).toBeInTheDocument();
    // «Открыть заново» — то же окно с нынешними получателями
    fireEvent.click(within(changed).getByRole("button", { name: "Открыть заново" }));
    expect(await screen.findByText("Азамат Тестов")).toBeInTheDocument();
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
          unreachable: [],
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

  it("ссылку создать не удалось: сказано, что документ не отправлен, и счёт не числится отправленным", async () => {
    const panel = await openIssued();
    server.use(
      http.post("*/eds/payments/:id/send", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Ссылку создать не удалось, документ не отправлен. Повторите.",
            source: "erp",
            details: { backend_status: 409, reason: "send_link_failed" },
          },
          { status: 409 },
        ),
      ),
    );

    fireEvent.click(await within(panel).findByRole("button", { name: "Отправить клиенту" }));
    await screen.findByText("Азамат Тестов");
    await confirmSend();

    expect(
      await screen.findByText("Ссылку создать не удалось, документ не отправлен. Повторите."),
    ).toBeInTheDocument();
    expect(sentInvoices).toEqual([]);
  });

  it("кто увидит, только войдя в Кабинет, назван отдельно и получателем не считается", async () => {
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
          unreachable: [{ name: "Мадина Тестова", address: "", sees_in_portal: true }],
          from_name: "",
          reply_to: [],
          reply_to_company_mailbox: true,
          language: "ru",
          attachment_pdf: false,
          token: "t-12345678",
        }),
      ),
    );

    fireEvent.click(await within(panel).findByRole("button", { name: "Отправить клиенту" }));
    expect(
      await screen.findByText("Мадина Тестова — увидит, только если сам войдёт в Кабинет"),
    ).toBeInTheDocument();
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Отправить" })).toBeDisabled();
  });

  it("не отправлен — сказано, что клиент его не видит; отправлен — когда, и «Отправить повторно»", async () => {
    const panel = await openIssued();
    expect(await within(panel).findByText("Клиент этот счёт ещё не видит.")).toBeVisible();

    fireEvent.click(within(panel).getByRole("button", { name: "Отправить клиенту" }));
    await screen.findByText("Азамат Тестов");
    await confirmSend();

    expect(await within(panel).findByText(/^Отправлен клиенту \d\d\.\d\d\.\d{4}\.$/)).toBeVisible();
    expect(within(panel).getByRole("button", { name: "Отправить повторно" })).toBeVisible();
    expect(within(panel).queryByText("Клиент этот счёт ещё не видит.")).toBeNull();
  });

  it("дата не записана (перенос): «Отправлен клиенту» без даты", async () => {
    const card = findInvoice(142);
    if (!card) throw new Error("fixture");
    server.use(
      http.get("*/eds/payments/:id", () =>
        HttpResponse.json({ ...card, sent_to_client: true, sent_to_client_on: null }),
      ),
    );
    const panel = await openIssued();
    expect(await within(panel).findByText("Отправлен клиенту.")).toBeVisible();
  });

  it("счёт отменили, пока окно открывали: окно говорит об этом, открывать заново нечего", async () => {
    const panel = await openIssued();
    server.use(
      http.get("*/eds/payments/:id/send-window", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            source: "erp",
            details: { reason: "send_not_available" },
          },
          { status: 409 },
        ),
      ),
    );
    fireEvent.click(await within(panel).findByRole("button", { name: "Отправить клиенту" }));
    const changed = await screen.findByRole("dialog", { name: "Документ изменился" });
    expect(within(changed).queryByRole("button", { name: "Открыть заново" })).toBeNull();
    expect(sentInvoices).toEqual([]);
  });

  it("ответ потерялся после отправки (502): второе нажатие не шлёт второго письма — «Уже отправлен клиенту»", async () => {
    const panel = await openIssued();
    // ERP отправил и пометил счёт, а до браузера ответ не дошёл
    server.use(
      http.post(
        "*/eds/payments/:id/send",
        async () => {
          const shown = (await (await fetch("/api/v1/eds/payments/142/send-window")).json()) as {
            token: string;
          };
          await fetch("/api/v1/eds/payments/142/send", {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ send_token: shown.token }),
          });
          return HttpResponse.json(
            { code: "BACKEND_UNAVAILABLE", message: "x", source: "erp", details: {} },
            { status: 502 },
          );
        },
        { once: true },
      ),
    );
    fireEvent.click(await within(panel).findByRole("button", { name: "Отправить клиенту" }));
    await screen.findByText("Азамат Тестов");
    await confirmSend();
    // карточка за окном перечиталась, а окно подписывает прежнее
    expect(await within(panel).findByText(/^Отправлен клиенту /)).toBeInTheDocument();
    expect(await screen.findByText(/^Ответ не получен, счёт мог уйти\./)).toBeInTheDocument();
    // значок занятости ещё гаснет и входит в имя кнопки
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Отправить$/ }));

    const changed = await screen.findByRole("dialog", { name: "Документ изменился" });
    expect(within(changed).getByText(/^Уже отправлен клиенту /)).toBeInTheDocument();
    expect(within(changed).getByText("Этим нажатием ничего не отправлено.")).toBeInTheDocument();
    expect(within(changed).queryByRole("button", { name: "Открыть заново" })).toBeNull();
    expect(sentInvoices).toEqual([142]);
  });
});
