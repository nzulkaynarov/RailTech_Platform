import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { findQuote } from "../../../mocks/fixtures/approvals";
import { renderAt, setupApprovalTests, signIn } from "../../../test/approvalsKit";
import { confirmSend } from "../../../test/confirmDialog";
import { decisionEl } from "../../../test/panel";
import { server } from "../../../test/server";

// QUOTE-PDF-SEND-CONFIRM: «Открыть PDF» в шапке карточки КП и окно «Отправить клиенту?» на каждом входе отправки.
setupApprovalTests();

const QUOTE = (n: number) => `/eds/drafts/${encodeURIComponent(`КП-2026/${String(n)}`)}`;

/** Записывает запросы к PDF, решению и отправке: ничего не уходит без подтверждения в окне. */
function spy() {
  const calls = { pdf: [] as string[], decision: [] as unknown[], send: [] as unknown[] };
  server.use(
    http.get("*/eds/quotes/:id/pdf", ({ params }) => {
      calls.pdf.push(String(params["id"]));
      return new HttpResponse(new Blob(["%PDF-1.4 demo"]), {
        headers: { "Content-Type": "application/pdf" },
      });
    }),
    http.post("*/eds/quotes/:id/decision", async ({ request }) => {
      calls.decision.push(await request.json());
      return HttpResponse.json({ code: "x", message: "x", source: "bff" }, { status: 500 });
    }),
    http.post("*/eds/quotes/:id/send", async ({ request }) => {
      calls.send.push(await request.json());
      return HttpResponse.json({ code: "x", message: "x", source: "bff" }, { status: 500 });
    }),
  );
  return calls;
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 300));

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Карточка КП: «Открыть PDF» в шапке", () => {
  it("кнопка есть и у неотправленного, и у отправленного КП; нажатие запрашивает PDF этого КП", async () => {
    URL.createObjectURL = vi.fn(() => "blob:quote");
    URL.revokeObjectURL = vi.fn();
    const calls = spy();
    signIn("manager@demo.example");
    renderAt(QUOTE(113));
    const header = await screen.findByRole("heading", { level: 1, name: "КП-2026/113" });
    expect(header).toBeVisible();

    const button = await screen.findByRole("button", { name: "Открыть PDF" });
    fireEvent.click(button);
    await waitFor(() => {
      expect(calls.pdf).toEqual([findQuote("КП-2026/113")?.id]);
    });
    cleanup();

    renderAt(QUOTE(115));
    expect(await screen.findByRole("button", { name: "Открыть PDF" })).toBeVisible();
  });

  it("PDF ещё готовится (202): сообщение «повторите», файла нет", async () => {
    const createUrl = vi.fn(() => "blob:quote");
    URL.createObjectURL = createUrl;
    server.use(
      http.get("*/eds/quotes/:id/pdf", () =>
        HttpResponse.json(
          { detail: "GENERATING", retry_after: 2 },
          { status: 202, headers: { "Retry-After": "0.01" } },
        ),
      ),
    );
    signIn("manager@demo.example");
    renderAt(QUOTE(113));
    fireEvent.click(await screen.findByRole("button", { name: "Открыть PDF" }));
    expect(await screen.findByText(/ещё готовится/i)).toBeVisible();
    expect(createUrl).not.toHaveBeenCalled();
  });

  it("PDF собрался, пока кнопка ждала: одно нажатие, файл сохранён, ошибки нет", async () => {
    const createUrl = vi.fn(() => "blob:quote");
    URL.createObjectURL = createUrl;
    URL.revokeObjectURL = vi.fn();
    let asked = 0;
    server.use(
      http.get("*/eds/quotes/:id/pdf", () => {
        asked += 1;
        return asked < 3
          ? HttpResponse.json(
              { detail: "GENERATING" },
              { status: 202, headers: { "Retry-After": "0.01" } },
            )
          : new HttpResponse("%PDF", { headers: { "Content-Type": "application/pdf" } });
      }),
    );
    signIn("manager@demo.example");
    renderAt(QUOTE(113));
    fireEvent.click(await screen.findByRole("button", { name: "Открыть PDF" }));
    await waitFor(() => {
      expect(createUrl).toHaveBeenCalledTimes(1);
    });
    expect(asked).toBe(3);
    expect(screen.queryByText(/ещё готовится/i)).toBeNull();
  });
});

describe("Окно «Отправить клиенту?»", () => {
  async function openApproval() {
    signIn("director@demo.example");
    renderAt(QUOTE(115));
    const panel = await decisionEl();
    const form = await within(panel).findByRole("form", { name: "Одобрение КП" });
    fireEvent.click(within(form).getByRole("button", { name: "Одобрить КП" }));
    return await screen.findByRole("dialog");
  }

  it("одобрение с каналами: окно — кому, каналы, «Открыть PDF»; запрос уходит только после «Отправить»", async () => {
    const calls = spy();
    const dialog = await openApproval();

    expect(
      within(dialog).getByText(/Отправить КП-2026\/115 \(версия \d+\) клиенту\?/),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("Кому")).toBeInTheDocument();
    expect(within(dialog).getByText("Как")).toBeInTheDocument();
    // одни и те же строки у КП, счёта и договора: адрес получателя и «Ответ придёт»
    expect(
      within(dialog).getByText("aliya@demo-trade.example", { exact: false }),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("Ответ придёт")).toBeInTheDocument();
    expect(
      within(dialog).getByText("manager@demo.example, входящий ящик компании"),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText("Telegram-бот: чаты компании, Кабинет, Почта"),
    ).toBeInTheDocument();
    // SIG-3: письмо — одна из «Как», значит названа подпись, которой оно уйдёт
    expect(
      await within(dialog).findByRole("button", { name: "Подпись: Прямой контакт" }),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Открыть PDF" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Отмена" })).toBeInTheDocument();
    expect(calls.decision).toEqual([]);

    await confirmSend();
    await waitFor(() => {
      expect(calls.decision).toEqual([
        {
          decision: "approve",
          channels: ["telegram", "cabinet", "email"],
          document_ids: [501, 502],
        },
      ]);
    });
  });

  it("контакт заявки удалён: окно пишет об этом, ссылки «Отметить главный» нет, «Отправить» недоступна", async () => {
    const quote = findQuote("КП-2026/115");
    const before = quote?.channels ?? null;
    if (quote && before) quote.channels = { ...before, contact_name: null, contact_archived: true };
    try {
      const dialog = await openApproval();

      expect(within(dialog).getByText("Контакт заявки удалён")).toBeInTheDocument();
      expect(within(dialog).queryByText("Получатель не выбран")).not.toBeInTheDocument();
      expect(
        within(dialog).queryByRole("link", { name: "Отметить главный контакт" }),
      ).not.toBeInTheDocument();
      expect(within(dialog).getByRole("button", { name: "Отправить" })).toBeDisabled();
    } finally {
      if (quote) quote.channels = before;
    }
  });

  it("контакт заявки удалён: «Сменить контакт заявки» открывает выбор людей компании; выбор уходит в смену контакта", async () => {
    const quote = findQuote("КП-2026/115");
    const before = quote?.channels ?? null;
    if (quote && before) quote.channels = { ...before, contact_name: null, contact_archived: true };
    sessionStorage.setItem("rt.mock.recipient-archived", "1"); // мок «людей компании» не отдаёт удалённого, как и ERP
    const sent: unknown[] = [];
    server.use(
      http.post("*/erp/calc/:number/contact", async ({ params, request }) => {
        sent.push([decodeURIComponent(String(params["number"])), await request.json()]);
        return new HttpResponse(null, { status: 500 });
      }),
    );
    try {
      const dialog = await openApproval();
      fireEvent.click(within(dialog).getByRole("button", { name: "Сменить контакт заявки" }));
      const picker = await within(dialog).findByRole("combobox", { name: "Контакт заявки" });
      fireEvent.mouseDown(picker);
      const live = await screen.findByText("Игорь Демо"); // список загрузился: иначе проверка ниже ничего не доказывает
      expect(screen.queryByText("Алия Демо")).not.toBeInTheDocument(); // удалённого в выборе нет
      fireEvent.click(live);
      await waitFor(() => {
        expect(sent).toEqual([["ЗВ-2026-104", { contact_id: "32" }]]);
      });
    } finally {
      if (quote) quote.channels = before;
      sessionStorage.removeItem("rt.mock.recipient-archived");
    }
  });

  it("«Отмена» ничего не отправляет", async () => {
    const calls = spy();
    const dialog = await openApproval();
    fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
    // окно закрывается с анимацией, которой в jsdom нет: проверяем, что запросов не было
    await settle();
    expect(calls.decision).toEqual([]);
    expect(calls.send).toEqual([]);
  });

  it("отчёт о доставке: «Отправить повторно» — окно с одним каналом; «Отмена» ничего не шлёт", async () => {
    const calls = spy();
    signIn("manager@demo.example");
    renderAt(QUOTE(113));
    const report = await screen.findByRole("list", { name: "Каналы отправки" });

    fireEvent.click(within(report).getByRole("button", { name: "Отправить повторно: Почта" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Почта")).toBeInTheDocument();
    expect(calls.send).toEqual([]);

    fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
    await settle();
    expect(calls.send).toEqual([]);
  });

  it("отчёт о доставке: после «Отправить» в окне уходит один запрос по этому каналу", async () => {
    const calls = spy();
    signIn("manager@demo.example");
    renderAt(QUOTE(113));
    const report = await screen.findByRole("list", { name: "Каналы отправки" });

    fireEvent.click(within(report).getByRole("button", { name: "Отправить повторно: Почта" }));
    await confirmSend();
    await waitFor(() => {
      expect(calls.send).toEqual([
        {
          channel: "email",
          idempotency_key: expect.stringMatching(/^[0-9a-f-]{36}$/) as string,
          document_ids: [],
        },
      ]);
    });
  });
});

describe("«Открыть PDF»: ERP не собирает файл", () => {
  it("409 с причиной — понятный текст, не общая ошибка", async () => {
    server.use(
      http.get("*/eds/quotes/:id/pdf", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            source: "erp",
            details: { reason: "below_cost", backend_status: 409 },
          },
          { status: 409 },
        ),
      ),
    );
    signIn("manager@demo.example");
    renderAt(QUOTE(113));
    fireEvent.click(await screen.findByRole("button", { name: "Открыть PDF" }));
    expect(await screen.findByText("PDF не собрать: цена ниже себестоимости.")).toBeInTheDocument();
  });
});

describe("Окно «Отправить клиенту?»: документы товаров", () => {
  async function openApproval() {
    signIn("director@demo.example");
    renderAt(QUOTE(115));
    const panel = await decisionEl();
    const form = await within(panel).findByRole("form", { name: "Одобрение КП" });
    fireEvent.click(within(form).getByRole("button", { name: "Одобрить КП" }));
    return await screen.findByRole("dialog");
  }

  it("документы позиций видны отмеченными; снятая отметка — документа нет в запросе", async () => {
    const calls = spy();
    const dialog = await openApproval();

    expect(within(dialog).getByText("Документы товаров")).toBeInTheDocument();
    const first = within(dialog).getByRole("checkbox", { name: /Сертификат соответствия/ });
    const second = within(dialog).getByRole("checkbox", { name: /Паспорт изделия/ });
    expect(first).toBeChecked();
    expect(second).toBeChecked();

    fireEvent.click(first);
    await confirmSend();
    await waitFor(() => {
      expect(calls.decision).toEqual([
        { decision: "approve", channels: ["telegram", "cabinet", "email"], document_ids: [502] },
      ]);
    });
  });

  it("КП без документов у позиций: блока нет", async () => {
    spy();
    signIn("manager@demo.example");
    renderAt(QUOTE(113));
    const report = await screen.findByRole("list", { name: "Каналы отправки" });
    fireEvent.click(within(report).getByRole("button", { name: "Отправить повторно: Почта" }));
    const dialog = await screen.findByRole("dialog");

    expect(within(dialog).queryByText("Документы товаров")).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("вложения больше предела: понятный отказ в окне, «Отправить» закрыта, запроса нет", async () => {
    const calls = spy();
    const quote = findQuote("КП-2026/115");
    if (!quote) throw new Error("нет КП-115");
    const original = quote.mail_documents;
    quote.mail_documents = original?.map((doc) => ({ ...doc, size_bytes: 9 * 1024 * 1024 }));
    try {
      const dialog = await openApproval();

      expect(
        within(dialog).getByText("Вложения больше 15 МБ — снимите отметку с части документов"),
      ).toBeInTheDocument();
      expect(within(dialog).getByRole("button", { name: "Отправить" })).toBeDisabled();
      expect(calls.decision).toEqual([]);

      fireEvent.click(within(dialog).getByRole("checkbox", { name: /Паспорт изделия/ }));
      await waitFor(() => {
        expect(within(dialog).getByRole("button", { name: "Отправить" })).toBeEnabled();
      });
    } finally {
      quote.mail_documents = original;
    }
  });

  it("отказ сервера по документу: слово причины, окно не принимает решение", async () => {
    server.use(
      http.post("*/eds/quotes/:id/decision", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            source: "erp",
            details: { reason: "send_failed", backend_code: "DOCUMENT_NOT_AVAILABLE" },
          },
          { status: 409 },
        ),
      ),
    );
    await openApproval();
    await confirmSend();

    expect(await screen.findByText(/документ товара больше не виден клиенту/)).toBeVisible();
  });
});
