import { fireEvent, screen, waitFor } from "@testing-library/react";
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
        reference="act:7"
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
    expect(screen.getByText(/выберите его в поле «Контакт заявки»/)).toBeInTheDocument();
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
