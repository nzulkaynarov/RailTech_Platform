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
        reference="act:7"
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
    recipients: [
      {
        name: "Демо Получатель",
        address: "a@demo.example",
        channels: ["email"],
        document_letter: true,
      },
    ],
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
              {
                name: "Новый Человеков",
                address: "new@demo.example",
                channels: ["email"],
                document_letter: true,
              },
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

describe("окно «Отправка»: строка «Подпись» (SIG-3)", () => {
  const person = (channels: OutboxWindow["recipients"][number]["channels"]) => ({
    name: "Алия Демо",
    address: "aliya@demo.example",
    channels,
    document_letter: channels.includes("email"),
    sees_in_portal: false,
  });

  it("письмо: названа подпись того, кто подпишет; спрашивается по адресам почты", async () => {
    let asked = "";
    server.use(
      http.get("*/api/v1/mail-signature", ({ request }) => {
        asked = new URL(request.url).search;
        return HttpResponse.json({
          selected: "direct",
          by_rule: "direct",
          by_address: [{ address: "aliya@demo.example", selected: "direct" }],
          options: [],
        });
      }),
    );
    open(() =>
      Promise.resolve({
        ...window(),
        recipients: [person(["email"])],
        channels: ["email"],
        reaches_nobody: false,
        signature_executor_id: 41,
      }),
    );
    expect(
      await screen.findByRole("button", { name: "Подпись: Прямой контакт" }, { timeout: 10_000 }),
    ).toBeInTheDocument();
    expect(screen.getByText("в письме")).toBeInTheDocument();
    expect(asked).toContain("to=aliya%40demo.example");
    expect(asked).toContain("executor_id=41");
  });

  it("письма нет (только Telegram) — строки подписи нет", async () => {
    open(() =>
      Promise.resolve({
        ...window(),
        recipients: [person(["telegram"])],
        channels: ["telegram"],
        reaches_nobody: false,
      }),
    );
    expect(await screen.findByText("Алия Демо", { exact: false })).toBeInTheDocument();
    expect(screen.queryByText("Подпись")).toBeNull();
  });

  const two = () =>
    Promise.resolve({
      ...window(),
      recipients: [
        person(["email"]),
        { ...person(["email"]), name: "Игорь Демо", address: "igor@demo.example" },
        // приглашённый в кабинет: письмо-уведомление без подписи сотрудника
        {
          ...person(["email"]),
          name: "Пётр Демо",
          address: "petr@demo.example",
          document_letter: false,
        },
      ],
      channels: ["email" as const],
      reaches_nobody: false,
      signature_executor_id: 41,
    });

  const option = (signature_set: "company" | "direct", lines: string[], hidden = false) => ({
    signature_set,
    name: "Тимур Демо",
    lines,
    hidden,
  });

  it("наборы разные — названы по адресам; переключение действует на все; чужие строки — по открытию выбора", async () => {
    const revealed: unknown[] = [];
    let saved: { to?: string[]; about?: unknown } = {};
    const found = {
      selected: null,
      by_rule: "direct",
      by_address: [
        { address: "aliya@demo.example", selected: "company" },
        { address: "igor@demo.example", selected: "direct" },
      ],
    };
    server.use(
      http.get("*/api/v1/mail-signature", () =>
        HttpResponse.json({
          ...found,
          options: [option("company", ["Менеджер"]), option("direct", [], true)],
        }),
      ),
      http.post("*/api/v1/mail-signature/reveal", async ({ request }) => {
        revealed.push(await request.json());
        return HttpResponse.json({
          ...found,
          options: [option("company", ["Менеджер"]), option("direct", ["+998 90 000-00-00"])],
        });
      }),
      http.put("*/api/v1/mail-signature", async ({ request }) => {
        saved = (await request.json()) as typeof saved;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    open(two);
    const button = await screen.findByRole(
      "button",
      { name: "Подпись: разные" },
      { timeout: 10_000 },
    );
    expect(screen.getByText("aliya@demo.example — Лицо компании")).toBeInTheDocument();
    expect(screen.getByText("igor@demo.example — Прямой контакт")).toBeInTheDocument();
    expect(revealed).toEqual([]);
    expect(screen.queryByText("в письме")).toBeNull();

    fireEvent.click(button);
    expect(await screen.findByText("+998 90 000-00-00")).toBeInTheDocument();
    expect(revealed).toEqual([
      { to: ["aliya@demo.example", "igor@demo.example"], language: "ru", executor_id: 41 },
    ]);
    fireEvent.click(screen.getByRole("radio", { name: /Лицо компании/ }));
    await waitFor(() => {
      expect(saved.to).toEqual(["aliya@demo.example", "igor@demo.example"]);
    });
    expect(saved.about).toEqual({ kind: "outgoing_document", id: "act:7" });
    expect(screen.queryByText(/petr@demo\.example —/)).toBeNull();
  }, 20_000);
});
