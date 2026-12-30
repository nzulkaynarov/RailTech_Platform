import { screen } from "@testing-library/react";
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
    sees_in_portal: false,
  });

  it("письмо: названа подпись того, кто подпишет; спрашивается по адресам почты", async () => {
    let asked = "";
    server.use(
      http.get("*/api/v1/mail-signature", ({ request }) => {
        asked = new URL(request.url).search;
        return HttpResponse.json({ selected: "direct", by_rule: "direct", options: [] });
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
});
