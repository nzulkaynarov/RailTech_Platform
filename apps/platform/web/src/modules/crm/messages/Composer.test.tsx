import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "../../../app/auth/useAuth";
import { AppProviders } from "../../../app/providers";
import { readMessages, resetMessages } from "../../../mocks/fixtures/messages";
import type { ConversationCard, Me } from "../../../shared/api/generated/model";
import { setupBotTests } from "../../../test/botKit";
import { server } from "../../../test/server";
import { Composer } from "./Composer";

// Редактор в jsdom не принимает ввод (contenteditable): поле с тем же id и подписью, но с отметкой, что это именно редактор.
vi.mock("../../../shared/ui/BodyEditor/BodyEditor", async () => {
  const { paragraphOf } = await import("../../../shared/ui/BodyEditor/bodyModel");
  return {
    BodyEditor: ({
      id,
      label,
      value,
      revision = 0,
      onChange,
    }: {
      id: string;
      label: string;
      value: { content?: { content?: { text?: string }[] }[] };
      revision?: number;
      onChange: (doc: unknown) => void;
    }) => (
      <textarea
        key={revision}
        data-testid="body-editor"
        defaultValue={(value.content ?? [])
          .map((block) => (block.content ?? []).map((node) => node.text ?? "").join(""))
          .join("\n\n")}
        id={id}
        aria-label={label}
        onChange={(event) => {
          onChange({ type: "doc", content: event.target.value.split("\n\n").map(paragraphOf) });
        }}
      />
    ),
  };
});

setupBotTests();
beforeEach(() => {
  resetMessages();
});

// Сотрудник с лидами и без `eds.memo.create`: помощник письма ему всё равно положен (общий помощник — всем сотрудникам)
const STAFF: Me = {
  id: "77",
  email: "staff@demo.example",
  name: "Сотрудник Без Документов",
  initials: "СБ",
  language: "ru",
  roles: [],
  modules: ["crm"],
  resources: { "crm.leads": "full" },
} as unknown as Me;

function cardOf(lead: string): ConversationCard {
  const row = readMessages().leads.find((l) => l.item.lead === lead);
  if (!row) throw new Error(lead);
  return {
    ...row.card,
    owner_mode: "manager",
    assigned: { id: STAFF.id, name: STAFF.name },
    my: { take: false, close: true, discard: true, reassign: false, reply: true },
  } as ConversationCard;
}

function show(card: ConversationCard) {
  render(
    <AppProviders>
      <AuthContext.Provider value={{ me: STAFF, mustChangePassword: false }}>
        <Composer card={card} />
      </AuthContext.Provider>
    </AppProviders>,
  );
}

describe("Поле ответа лиду: чужой лид (LEAD-OWNER-1)", () => {
  const other = { id: 999, name: "Тимур Коллегин" };

  it("«заберите лида» — только там, где «Взять» есть", () => {
    show({
      ...cardOf("L-2050"),
      owner_mode: "manager",
      assigned: other,
      my: { take: true, close: true, discard: true, reassign: true, reply: false },
    } as unknown as ConversationCard);
    expect(screen.getByText("Чтобы ответить, заберите лида")).toBeVisible();
  });

  it("лид у коллеги и «Взять» нет — подсказка называет, кто ведёт и кто может ответить", () => {
    show({
      ...cardOf("L-2050"),
      owner_mode: "manager",
      assigned: other,
      my: {
        take: false,
        close: false,
        discard: false,
        reassign: false,
        reply: false,
        who_can: [other],
      },
    } as unknown as ConversationCard);
    expect(screen.queryByText("Чтобы ответить, заберите лида")).toBeNull();
    expect(screen.getByText("Лида ведёт Тимур Коллегин. Это делает: Тимур Коллегин")).toBeVisible();
    expect(screen.getByLabelText("Сообщение клиенту")).toBeDisabled();
  });

  it("свободный лид: ответ открыт по «reply», отдельного «Взять» не требует", () => {
    show({
      ...cardOf("L-2050"),
      owner_mode: "paused",
      assigned: null,
      my: { take: true, close: true, discard: true, reassign: false, reply: true },
    } as unknown as ConversationCard);
    expect(screen.getByLabelText("Сообщение клиенту")).toBeEnabled();
  });
});

describe("Поле ответа лиду: один редактор для письма", () => {
  it("по почте — общий редактор и помощник письма, даже без права автора документов; старой подсказки нет", () => {
    show(cardOf("L-2081"));
    expect(screen.getByTestId("body-editor")).toHaveAccessibleName("Сообщение клиенту");
    expect(screen.getByRole("button", { name: "Подготовить текст" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Перевести на английский" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Подсказать ответ" })).toBeNull();
  });

  it("в Telegram — простое поле и прежняя подсказка, редактора нет", () => {
    show(cardOf("L-2050"));
    expect(screen.queryByTestId("body-editor")).toBeNull();
    expect(screen.getByLabelText("Сообщение клиенту").tagName).toBe("TEXTAREA");
    expect(screen.getByRole("button", { name: "Подсказать ответ" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Подготовить текст" })).toBeNull();
  });

  it("«Заметка команде» по почте — простое поле без редактора", () => {
    show(cardOf("L-2081"));
    fireEvent.click(screen.getByText("Заметка команде"));
    expect(screen.queryByTestId("body-editor")).toBeNull();
    expect(screen.getByLabelText("Заметка для команды")).toBeVisible();
  });

  it("помощник получает контекст письма (тема, адресат, последнее письмо клиента), черновик встаёт в редактор и уходит структурным телом", async () => {
    let served = false;
    const message = (id: number, author: string, text: string) => ({
      id,
      author,
      author_name: null,
      text,
      channel: "telegram",
      context: null,
      created_at: "2026-11-30T09:00:00Z",
      attachments: [],
      delivery: null,
    });
    server.use(
      http.get("*/crm/messages/:lead/thread", () => {
        served = true;
        return HttpResponse.json({
          items: [
            message(1, "lead", "Первое письмо"),
            message(2, "lead", "Пришлите прайс на рельсовые скрепления"),
            message(3, "manager", "Уточню и отвечу"),
          ],
          notes: [],
          has_more: false,
        });
      }),
    );
    show(cardOf("L-2081"));
    await waitFor(() => {
      expect(served).toBe(true);
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
    let asked: Record<string, unknown> = {};
    let sent: { text?: string; body?: { version: number; doc: unknown } } = {};
    server.use(
      http.post("*/eds/letter-assist", async ({ request }) => {
        asked = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          suggestion_id: "7b1c0d2e-3f4a-4b5c-8d6e-0f1a2b3c4d5e",
          body: {
            version: 1,
            lang: "ru",
            doc: {
              type: "doc",
              content: [{ type: "paragraph", content: [{ type: "text", text: "Прайс пришлём." }] }],
            },
          },
          back_translation: null,
        });
      }),
      http.post("*/crm/messages/:lead/reply", async ({ request }) => {
        sent = (await request.json()) as typeof sent;
        return HttpResponse.json({ id: 501 });
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Подготовить текст" }));
    fireEvent.change(await screen.findByLabelText("О чём письмо"), {
      target: { value: "Прислать прайс" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Подготовить" }));
    await waitFor(() => {
      expect(screen.getByTestId("body-editor")).toHaveValue("Прайс пришлём.");
    });
    expect(asked).toMatchObject({
      action: "draft",
      brief: "Прислать прайс",
      subject: "L-2081",
      recipient: "dilbar@example.org",
      incoming_text: "Пришлите прайс на рельсовые скрепления",
    });

    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));
    await waitFor(() => {
      expect(sent.body?.version).toBe(1);
    });
    expect(sent.text).toBeUndefined();
    expect(JSON.stringify(sent.body?.doc)).toContain("Прайс пришлём.");
  });

  it("в Telegram уходит простой текст, как раньше", async () => {
    show(cardOf("L-2050"));
    let sent: Record<string, unknown> = {};
    server.use(
      http.post("*/crm/messages/:lead/reply", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: 502 });
      }),
    );
    fireEvent.change(screen.getByLabelText("Сообщение клиенту"), {
      target: { value: "Счёт пришлю до 17:00" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));
    await waitFor(() => {
      expect(sent["text"]).toBe("Счёт пришлю до 17:00");
    });
    expect(sent["body"]).toBeUndefined();
  });

  it("по почте — «Копия: …» из письма клиента; убранный адрес не уходит, отправка несёт список копии", async () => {
    show({ ...cardOf("L-2081"), reply_cc: ["boss@client.example", "buh@client.example"] });
    expect(screen.getByText("Копия:")).toBeVisible();
    expect(screen.getByText("boss@client.example")).toBeVisible();
    expect(screen.getByText("buh@client.example")).toBeVisible();
    let sent: { cc?: string[]; via?: string } = {};
    server.use(
      http.post("*/crm/messages/:lead/reply", async ({ request }) => {
        sent = (await request.json()) as typeof sent;
        return HttpResponse.json({ id: 503 });
      }),
    );

    fireEvent.click(screen.getByLabelText("Убрать из копии: boss@client.example"));
    expect(screen.queryByText("boss@client.example")).toBeNull();
    fireEvent.change(screen.getByTestId("body-editor"), { target: { value: "Ответ" } });
    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));

    await waitFor(() => {
      expect(sent.cc).toEqual(["buh@client.example"]);
    });
    expect(sent.via).toBe("email");
    // Письмо только в очереди: «отправлено клиенту» при клике не говорим (SEND-TRUE-1)
    expect(await screen.findByText("Письмо поставлено в отправку")).toBeVisible();
    expect(screen.queryByText("Отправлено клиенту")).toBeNull();
  });

  it("канал сменился, пока набирали (409): письмо не ушло, сотруднику сказано обновить переписку", async () => {
    show({ ...cardOf("L-2081"), reply_cc: [] });
    server.use(
      http.post("*/crm/messages/:lead/reply", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "channel changed",
            source: "crm",
            details: { reason: "reply_channel_changed" },
          },
          { status: 409 },
        ),
      ),
    );
    fireEvent.change(screen.getByTestId("body-editor"), { target: { value: "Ответ" } });
    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));

    expect(await screen.findByText(/Обновите переписку/)).toBeVisible();
  });

  it("без копии в письме строки «Копия» нет", () => {
    show({ ...cardOf("L-2081"), reply_cc: [] });
    expect(screen.queryByText("Копия:")).toBeNull();
  });
});

describe("Строка «Подпись» под «Отправить» (SIG-3)", () => {
  beforeEach(() => {
    window.localStorage.removeItem("rt-pf-mock-mail-signature");
  });

  it("письмо: названа подпись по правилу, переключение в одно нажатие уходит с письмом и запоминается", async () => {
    let sent: { signature_set?: string } = {};
    server.use(
      http.post("*/crm/messages/:lead/reply", async ({ request }) => {
        sent = (await request.json()) as typeof sent;
        return HttpResponse.json({ id: 504 });
      }),
    );
    const view = cardOf("L-2081");
    show({ ...view, reply_cc: [] });

    fireEvent.click(await screen.findByRole("button", { name: "Подпись: Лицо компании" }));
    expect(screen.getByText("по умолчанию")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /Прямой контакт/ }));
    expect(await screen.findByRole("button", { name: "Подпись: Прямой контакт" })).toBeVisible();

    fireEvent.change(screen.getByTestId("body-editor"), { target: { value: "Ответ" } });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Отправить" })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));
    await waitFor(() => {
      expect(sent.signature_set).toBe("direct");
    });
  });

  it("ответ в Telegram — без строки подписи", () => {
    show(cardOf("L-2050"));
    expect(screen.queryByText("Подпись:")).toBeNull();
  });

  it("подпись не перечиталась после переключения — письмо уходит без названного набора", async () => {
    let sent: Record<string, unknown> | null = null;
    server.use(
      http.post("*/crm/messages/:lead/reply", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: 505 });
      }),
    );
    show({ ...cardOf("L-2081"), reply_cc: [] });
    fireEvent.click(await screen.findByRole("button", { name: "Подпись: Лицо компании" }));
    // переключили, а перечитать подпись не вышло: прежний набор из памяти экрана серверу не называется
    server.use(
      http.get("*/crm/messages/:lead/signature", () =>
        HttpResponse.json({ code: "X", message: "x", source: "bff" }, { status: 500 }),
      ),
    );
    fireEvent.click(screen.getByRole("radio", { name: /Прямой контакт/ }));
    expect(
      await screen.findByText("Подпись подставится при отправке", undefined, { timeout: 10_000 }),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByTestId("body-editor"), { target: { value: "Ответ" } });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Отправить" })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));
    await waitFor(() => {
      expect(sent).not.toBeNull();
    });
    expect(sent).not.toHaveProperty("signature_set");
  }, 20_000);
});
