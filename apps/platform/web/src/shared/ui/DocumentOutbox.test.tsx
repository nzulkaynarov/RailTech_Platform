import { fireEvent, screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { AuthContext } from "../../app/auth/useAuth";
import { renderUi } from "../../test/renderUi";
import { server } from "../../test/server";
import type { Me, OutboxWindow } from "../api/generated/model";
import { ApiError } from "../api/errors";
import { DocumentOutbox } from "./DocumentOutbox";

// WAY-BILL-1: окно «Отправка» называет выход — кто может при отказе по праву, карточка контрагента без получателей
const window = (): OutboxWindow => ({
  kind: "act",
  number: "A-1",
  title: "Акт",
  recipients: [],
  channels: [],
  reaches_nobody: true,
  company_id: 7,
  unreachable: [],
  from_name: "",
  reply_to: [],
  reply_to_company_mailbox: true,
  language: "ru",
  attachment_pdf: false,
  token: "token-123",
});

const me = (level: "read" | "full") => ({ resources: { "crm.clients": level } }) as unknown as Me;

const open = (load: () => Promise<OutboxWindow>, level: "read" | "full" = "full") =>
  renderUi(
    <AuthContext.Provider value={{ me: me(level), mustChangePassword: false }}>
      <DocumentOutbox
        queryKey={["way-bill-1", Math.random()]}
        load={load}
        title={() => "Окно"}
        pdf={null}
        onOk={() => undefined}
        onCancel={() => undefined}
      />
    </AuthContext.Provider>,
  );

describe("окно «Отправка»: отказы с выходом", () => {
  it("нет права — причина, кто может и что сделать", async () => {
    const refusal = new ApiError(403, "FORBIDDEN", "x", "erp", { reason: "role_not_permitted" });
    refusal.whoCan = [{ name: "Дарья Директорова", position: "Директор" }];
    open(() => Promise.reject(refusal));
    expect(
      await screen.findByText(
        "У вас нет такой возможности. Это могут: Дарья Директорова. Попросите кого-то из них отправить документ.",
        undefined,
        { timeout: 10_000 },
      ),
    ).toBeInTheDocument();
  });

  it("получателей нет — ссылка в карточку контрагента", async () => {
    open(() => Promise.resolve(window()));
    const link = await screen.findByRole("link", { name: "Добавить человека контрагента" });
    expect(link).toHaveAttribute(
      "href",
      "/crm/clients?partner=7&part=client&panel=open&tab=card&add=person",
    );
  });

  it("человек с почтой, которому письмо не идёт, — сказано почему и что изменить", async () => {
    open(() =>
      Promise.resolve({
        ...window(),
        unreachable: [
          { name: "Новый Человеков", address: "new@demo.example", sees_in_portal: false },
        ],
      }),
    );
    expect(
      await screen.findByText(/Новый Человеков · new@demo\.example — письмо ему не отправляется/),
    ).toBeInTheDocument();
    expect(screen.getByText(/сделайте его контактом заявки/)).toBeInTheDocument();
  });

  it("кому добавлять не положено — имена вместо ссылки", async () => {
    server.use(
      http.get("*/me/capability-holders", () =>
        HttpResponse.json({ known: true, items: [{ id: "1", name: "Демо Менеджеров" }] }),
      ),
    );
    open(() => Promise.resolve(window()), "read");
    expect(
      await screen.findByText("Добавить человека контрагента могут: Демо Менеджеров."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
  });
});

describe("окно «Отправка»: «сделайте его контактом заявки» делается здесь же", () => {
  const skipped = () => ({
    ...window(),
    recipients: [
      { key: "1", name: "Демо Получатель", address: "a@demo.example", channel: "email" },
    ],
    reaches_nobody: false,
    request_number: "ЗК-2026-001",
    unreachable: [{ name: "Новый Человеков", address: "new@demo.example", sees_in_portal: false }],
  });
  const card = (canChange: boolean) =>
    server.use(
      http.get("*/erp/calc-request/:number", () =>
        HttpResponse.json({
          number: "ЗК-2026-001",
          contact: {
            id: "5",
            name: "Демо Получатель",
            is_archived: false,
            company_id: "7",
            can_change: canChange,
          },
        }),
      ),
    );

  it("кто может сменить контакт — кнопка открывает выбор прямо в окне", async () => {
    card(true);
    open(() => Promise.resolve(skipped() as OutboxWindow));
    fireEvent.click(await screen.findByRole("button", { name: "Сменить контакт заявки" }));
    expect(await screen.findByRole("combobox")).toBeInTheDocument();
  });

  it("кому нельзя — сказано, чьё это право, без кнопки", async () => {
    card(false);
    open(() => Promise.resolve(skipped() as OutboxWindow));
    expect(
      await screen.findByText(/Контакт заявки ЗК-2026-001 меняет её ответственный/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Сменить контакт заявки" })).toBeNull();
  });
});
