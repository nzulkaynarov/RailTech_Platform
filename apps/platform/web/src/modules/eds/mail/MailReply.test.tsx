import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { AuthContext } from "../../../app/auth/useAuth";
import { AppProviders } from "../../../app/providers";
import type { InboundMail, Me } from "../../../shared/api/generated/model";
import { setupLetterTests } from "../../../test/lettersKit";
import { server } from "../../../test/server";
import { Reply } from "./MailReply";

// Редактор в jsdom не принимает ввод (contenteditable): поле с тем же id и подписью; сам редактор проверяют e2e в браузере.
vi.mock("../../../shared/ui/BodyEditor/BodyEditor", async () => {
  const { paragraphOf } = await import("../../../shared/ui/BodyEditor/bodyModel");
  return {
    BodyEditor: ({
      id,
      label,
      onChange,
    }: {
      id: string;
      label: string;
      onChange: (doc: unknown) => void;
    }) => (
      <textarea
        id={id}
        aria-label={label}
        onChange={(event) => {
          onChange({ type: "doc", content: [paragraphOf(event.target.value)] });
        }}
      />
    ),
  };
});

setupLetterTests();

// Сотрудник без `eds.memo.create`: помощник письма ему положен (общий помощник — всем сотрудникам)
const STAFF = {
  id: "77",
  email: "staff@demo.example",
  name: "Сотрудник Без Документов",
  initials: "СБ",
  language: "ru",
  roles: [],
  modules: ["eds"],
  resources: { "eds.inbox": "full" },
} as unknown as Me;

const MAIL = {
  id: 18,
  subject: "Срок поставки",
  status: "in_work",
  text: "Просим подтвердить срок поставки партии.",
  reply_to: "supplier@example.org",
  reply_options: ["supplier@example.org"],
  reply_all_copy: [],
} as unknown as InboundMail;

describe("Ответ на письмо: общий помощник", () => {
  it("помощник виден сотруднику без права автора документов и получает тему и адресата письма", async () => {
    let asked: Record<string, unknown> = {};
    server.use(
      http.post("*/eds/letter-assist", async ({ request }) => {
        asked = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          suggestion_id: "7b1c0d2e-3f4a-4b5c-8d6e-0f1a2b3c4d5e",
          body: { version: 1, lang: "ru", doc: { type: "doc", content: [{ type: "paragraph" }] } },
          back_translation: null,
        });
      }),
    );
    render(
      <AppProviders>
        <AuthContext.Provider value={{ me: STAFF, mustChangePassword: false }}>
          <Reply mail={MAIL} reload={() => undefined} />
        </AuthContext.Provider>
      </AppProviders>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Подготовить текст" }));
    fireEvent.change(await screen.findByLabelText("О чём письмо"), {
      target: { value: "Подтвердить срок" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Подготовить" }));
    await waitFor(() => {
      expect(asked["action"]).toBe("draft");
    });
    expect(asked).toMatchObject({
      brief: "Подтвердить срок",
      subject: "Срок поставки",
      recipient: "supplier@example.org",
      incoming_text: "Просим подтвердить срок поставки партии.",
    });
  });
});

describe("Ответ на письмо: строка «Подпись» (SIG-3)", () => {
  it("названа подпись того, что уйдёт; переключённый набор уходит вместе с ответом", async () => {
    window.localStorage.removeItem("rt-pf-mock-mail-signature");
    let sent: { signature_set?: string } = {};
    server.use(
      http.post("*/inbound-mail/:id/reply", async ({ request }) => {
        sent = (await request.json()) as typeof sent;
        return HttpResponse.json(MAIL);
      }),
    );
    render(
      <AppProviders>
        <AuthContext.Provider value={{ me: STAFF, mustChangePassword: false }}>
          <Reply mail={MAIL} reload={() => undefined} />
        </AuthContext.Provider>
      </AppProviders>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Подпись: Прямой контакт" }));
    fireEvent.click(screen.getByRole("radio", { name: /Лицо компании/ }));
    expect(await screen.findByRole("button", { name: "Подпись: Лицо компании" })).toBeVisible();
    fireEvent.change(screen.getByLabelText(/Ответ|Текст/), { target: { value: "Подтверждаем" } });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Отправить ответ" })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: "Отправить ответ" }));
    await waitFor(() => {
      expect(sent.signature_set).toBe("company");
    });
  });

  it("подпись не перечиталась после переключения — ответ уходит без названного набора", async () => {
    window.localStorage.removeItem("rt-pf-mock-mail-signature");
    let sent: Record<string, unknown> | null = null;
    server.use(
      http.post("*/inbound-mail/:id/reply", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(MAIL);
      }),
    );
    render(
      <AppProviders>
        <AuthContext.Provider value={{ me: STAFF, mustChangePassword: false }}>
          <Reply mail={MAIL} reload={() => undefined} />
        </AuthContext.Provider>
      </AppProviders>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Подпись: Прямой контакт" }));
    // переключили, а перечитать подпись не вышло: прежний набор из памяти экрана серверу не называется
    server.use(
      http.get("*/inbound-mail/:id/signature", () =>
        HttpResponse.json({ code: "X", message: "x", source: "bff" }, { status: 500 }),
      ),
    );
    fireEvent.click(screen.getByRole("radio", { name: /Лицо компании/ }));
    expect(
      await screen.findByText("Подпись подставится при отправке", undefined, { timeout: 10_000 }),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Ответ|Текст/), { target: { value: "Подтверждаем" } });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Отправить ответ" })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole("button", { name: "Отправить ответ" }));
    await waitFor(() => {
      expect(sent).not.toBeNull();
    });
    expect(sent).not.toHaveProperty("signature_set");
  }, 20_000);
});
