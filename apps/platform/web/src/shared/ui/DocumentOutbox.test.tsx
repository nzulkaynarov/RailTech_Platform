import { fireEvent, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { AuthContext } from "../../app/auth/useAuth";
import { renderUi } from "../../test/renderUi";
import { server } from "../../test/server";
import { chooseOption } from "../../test/fields";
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

const open = (
  load: () => Promise<OutboxWindow>,
  level: "read" | "full" = "full",
  onOk: (token: string) => void = () => undefined,
) =>
  renderUi(
    <AuthContext.Provider value={{ me: me(level), mustChangePassword: false }}>
      <DocumentOutbox
        queryKey={["way-bill-1", Math.random()]}
        load={load}
        title={() => "Окно"}
        pdf={null}
        onOk={onOk}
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
  const skipped = (): OutboxWindow => ({
    ...window(),
    recipients: [{ name: "Демо Получатель", address: "a@demo.example", channels: ["email"] }],
    reaches_nobody: false,
    request_number: "ЗК-2026-001",
    unreachable: [{ name: "Новый Человеков", address: "new@demo.example", sees_in_portal: false }],
  });
  const card = (canChange: boolean, executor: { id: number; name: string } | null = null) => {
    server.use(
      http.get("*/erp/calc-request/:number", () =>
        HttpResponse.json({
          number: "ЗК-2026-001",
          executor,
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
  };

  it("кто может сменить контакт — кнопка открывает выбор прямо в окне", async () => {
    card(true);
    open(() => Promise.resolve(skipped()));
    fireEvent.click(await screen.findByRole("button", { name: "Сменить контакт заявки" }));
    expect(await screen.findByRole("combobox")).toBeInTheDocument();
  });

  it("кому нельзя — сказано, чьё это право, без кнопки", async () => {
    card(false);
    open(() => Promise.resolve(skipped()));
    expect(
      await screen.findByText(/Контакт заявки ЗК-2026-001 меняет её ответственный/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Сменить контакт заявки" })).toBeNull();
  });

  it("право названо по имени ответственного", async () => {
    card(false, { id: 3, name: "Демо Ответственный" });
    open(() => Promise.resolve(skipped()));
    expect(
      await screen.findByText(/меняет ответственный за неё: Демо Ответственный/),
    ).toBeInTheDocument();
  });

  it("заявка не загрузилась — это не «меняет ответственный»: свой текст и «Повторить»", async () => {
    let fail = true;
    card(true);
    server.use(
      http.get("*/erp/calc-request/:number", () =>
        fail ? HttpResponse.json({}, { status: 500 }) : undefined,
      ),
    );
    open(() => Promise.resolve(skipped()));
    expect(
      await screen.findByText(/Не удалось загрузить контакт заявки ЗК-2026-001/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/меняет её ответственный/)).toBeNull();

    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(
      await screen.findByRole("button", { name: "Сменить контакт заявки" }),
    ).toBeInTheDocument();
  });

  it("после смены контакта окно перечитывает получателей, и отправка идёт с новой подписью", async () => {
    card(true);
    server.use(
      http.get("*/people/counterparties/:id/people", () =>
        HttpResponse.json({
          items: [
            { id: "5", name: "Демо Получатель", position: null, email: "a@demo.example" },
            { id: "6", name: "Новый Человеков", position: null, email: "new@demo.example" },
          ],
        }),
      ),
      http.put("*/erp/calc/:number/contact", () => HttpResponse.json({})),
      http.post("*/erp/calc/:number/contact", () => HttpResponse.json({})),
      http.patch("*/erp/calc/:number/contact", () => HttpResponse.json({})),
    );
    let changed = false;
    const load = () => {
      const next: OutboxWindow = changed
        ? {
            ...skipped(),
            recipients: [
              { name: "Новый Человеков", address: "new@demo.example", channels: ["email"] },
            ],
            unreachable: [],
            token: "token-456",
          }
        : skipped();
      changed = true;
      return Promise.resolve(next);
    };
    const onOk = vi.fn();
    open(load, "full", onOk);

    fireEvent.click(await screen.findByRole("button", { name: "Сменить контакт заявки" }));
    await chooseOption(await screen.findByRole("combobox"), "Новый Человеков");
    await waitFor(() => {
      expect(screen.queryByTestId("outbox-contact-fix")).toBeNull();
    });
    expect(screen.getByRole("dialog")).toHaveTextContent("new@demo.example");
    expect(screen.getByRole("dialog")).not.toHaveTextContent("a@demo.example");
    fireEvent.click(screen.getByRole("button", { name: "Отправить" }));

    expect(onOk).toHaveBeenCalledWith("token-456");
  });
});
