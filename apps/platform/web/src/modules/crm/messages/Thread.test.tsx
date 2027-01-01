import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { AppProviders } from "../../../app/providers";
import { setupBotTests } from "../../../test/botKit";
import { server } from "../../../test/server";
import { Thread } from "./Thread";

setupBotTests();

const MAIL_ID = 2_000_000_018;

function showThread() {
  render(
    <AppProviders>
      <MemoryRouter>
        <Thread lead="L-2081" name="Дильбар Почтова" />
      </MemoryRouter>
    </AppProviders>,
  );
}

function thread(items: unknown[], extra: Record<string, unknown> = {}) {
  return HttpResponse.json({ items, notes: [], has_more: false, ...extra });
}

const base = {
  author: "lead",
  author_name: "Дильбар Почтова",
  context: null,
  created_at: "2026-12-16T09:00:00Z",
  attachments: [],
  delivery: null,
};

describe("Переписка лида: письма клиента и ошибки", () => {
  it("письмо показано с темой, текстом, копией и свёрнутой цитатой; открывается письмо", async () => {
    server.use(
      http.get("*/crm/messages/:lead/thread", () =>
        thread([
          {
            ...base,
            id: MAIL_ID,
            channel: "email",
            text: "Нужен прайс на задвижки",
            letter: {
              mail_id: 18,
              subject: "Запрос прайса",
              from_email: "dilbar@example.org",
              from_name: "Дильбар Почтова",
              cc: ["boss@client.example"],
              quote: "> прошлое письмо",
            },
          },
        ]),
      ),
    );
    showThread();

    expect(await screen.findByText("Нужен прайс на задвижки")).toBeVisible();
    expect(screen.getByText("Тема: Запрос прайса")).toBeVisible();
    expect(screen.getByText("Копия: boss@client.example")).toBeVisible();
    expect(screen.getByText("Цитата и подпись")).toBeVisible();
    expect(screen.getByRole("link", { name: "Открыть письмо" })).toHaveAttribute(
      "href",
      "/eds/mail/18",
    );
  });

  it("письмо неподтверждённого отправителя помечено словами", async () => {
    server.use(
      http.get("*/crm/messages/:lead/thread", () =>
        thread([
          {
            ...base,
            id: MAIL_ID,
            channel: "email",
            text: "Письмо",
            letter: {
              mail_id: 18,
              subject: "Тема",
              from_email: "a@b.example",
              from_name: null,
              cc: [],
              quote: null,
              sender_check: "unverified",
            },
          },
        ]),
      ),
    );
    showThread();

    expect(await screen.findByText("Отправитель не подтверждён")).toBeVisible();
  });

  it("ошибка загрузки — не «Сообщений пока нет»: сообщение об ошибке и «Повторить», после неё лента", async () => {
    let calls = 0;
    server.use(
      http.get("*/crm/messages/:lead/thread", () => {
        calls += 1;
        if (calls <= 2) {
          // запрос и один автоповтор
          return HttpResponse.json(
            { code: "BACKEND_UNAVAILABLE", message: "CRM не отвечает", source: "bff" },
            { status: 503 },
          );
        }
        return thread([
          { ...base, id: 5, channel: "telegram", text: "Здравствуйте", letter: null },
        ]);
      }),
    );
    showThread();

    expect(
      await screen.findByText("Не удалось загрузить переписку", {}, { timeout: 4000 }),
    ).toBeVisible();
    expect(screen.queryByText("Сообщений пока нет")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByText("Здравствуйте")).toBeVisible();
    expect(calls).toBe(3);
  });

  it("403 — «Нет доступа к переписке» и, если CRM назвала, кто её читает; «Повторить» не предлагается", async () => {
    server.use(
      http.get("*/crm/messages/:lead/thread", () =>
        HttpResponse.json(
          {
            code: "FORBIDDEN",
            message: "Нет доступа",
            source: "crm",
            details: { assigned_user_name: "Дилшод Менеджеров" },
          },
          { status: 403 },
        ),
      ),
    );
    showThread();

    expect(await screen.findByText("Нет доступа к переписке")).toBeVisible();
    expect(screen.getByText("Переписку читает Дилшод Менеджеров")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Повторить" })).toBeNull();
    expect(screen.queryByText("Сообщений пока нет")).toBeNull();
  });

  it("«Сообщений пока нет» — только у настоящей пустой переписки", async () => {
    server.use(http.get("*/crm/messages/:lead/thread", () => thread([])));
    showThread();
    await waitFor(() => {
      expect(screen.getByText("Сообщений пока нет")).toBeVisible();
    });
  });

  it("«Показать раньше» отсчитывает от обычного сообщения, а не от номера письма", async () => {
    const seen: (string | null)[] = [];
    server.use(
      http.get("*/crm/messages/:lead/thread", ({ request }) => {
        const before = new URL(request.url).searchParams.get("before");
        seen.push(before);
        if (before)
          return thread([{ ...base, id: 3, channel: "telegram", text: "Давно", letter: null }]);
        return thread(
          [
            {
              ...base,
              id: MAIL_ID,
              channel: "email",
              text: "Письмо",
              created_at: "2026-12-16T08:00:00Z",
              letter: {
                mail_id: 18,
                subject: "Тема",
                from_email: "a@b.example",
                from_name: null,
                cc: [],
                quote: null,
              },
            },
            { ...base, id: 40, channel: "telegram", text: "Новее", letter: null },
          ],
          { has_more: true },
        );
      }),
    );
    showThread();

    fireEvent.click(await screen.findByRole("button", { name: /раньше/i }));
    expect(await screen.findByText("Давно")).toBeVisible();
    expect(seen.at(-1)).toBe("40");
  });
});

const reply = { ...base, id: 41, author: "manager", channel: "email", text: "Прайс во вложении" };

describe("Переписка лида: состояние письма ответа (SEND-TRUE-1)", () => {
  it("не доставлено — причина и «Отправить ещё раз»; после повтора письмо в отправке", async () => {
    let resent = "";
    const mail = { id: "7", state: "failed", reason: "mailbox_not_found", can_resend: true };
    server.use(
      http.get("*/crm/messages/:lead/thread", () =>
        thread([{ ...reply, mail: resent ? { ...mail, id: "8", state: "queued" } : mail }]),
      ),
      http.post("*/mail/sent/:id/resend", ({ params }) => {
        resent = String(params["id"]);
        return HttpResponse.json({ id: "8", status: "queued" }, { status: 201 });
      }),
    );
    showThread();

    expect(await screen.findByText("Не доставлено. Такого почтового ящика нет")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Отправить ещё раз" }));

    expect(await screen.findByText("Поставлено в отправку")).toBeVisible();
    expect(resent).toBe("7");
    expect(screen.queryByRole("button", { name: "Отправить ещё раз" })).toBeNull();
  });

  it("принято сервером — без слова «доставлено» и без кнопки; чужому — причина без кнопки", async () => {
    server.use(
      http.get("*/crm/messages/:lead/thread", () =>
        thread([
          { ...reply, mail: { id: "7", state: "sent", reason: null, can_resend: false } },
          {
            ...reply,
            id: 42,
            mail: { id: "9", state: "failed", reason: "refused", can_resend: false },
          },
        ]),
      ),
    );
    showThread();

    expect(await screen.findByText("Принято почтовым сервером")).toBeVisible();
    expect(screen.getByText("Не доставлено. Почтовый сервер его не принял")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Отправить ещё раз" })).toBeNull();
  });
});
