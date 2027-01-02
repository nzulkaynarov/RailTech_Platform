import { fireEvent, screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { MOCK_MAIL_REFUSED_KEY } from "../../../mocks/mailDelivery";
import { readProjects, toCard } from "../../../mocks/fixtures/projects";
import { findInvoice } from "../../../mocks/fixtures/payments";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";
import { server } from "../../../test/server";

setupProjectTests();

/** SEND-TRUE-2: письмо со счётом — состояние на самом счёте; при отказе «Отправить ещё раз» — то же окно «Отправка». */

const FAILED = "Не дошло. Такого почтового ящика нет";

async function documents() {
  signIn("accountant@demo.example");
  renderAt(`/eds/projects/${encodeURIComponent("ПР-2026-097")}`);
  return screen.findByRole("region", { name: "Документы проекта" });
}

function projectWith(
  mail: { state: string; reason: string | null; queued_on?: string },
  canSend = true,
  status = "issued",
) {
  server.use(
    http.get("*/eds/projects/:ref", () => {
      const source = readProjects().find((p) => p.id === 97);
      if (!source) throw new Error("no project 97");
      const card = toCard(source, true);
      return HttpResponse.json({
        ...card,
        invoices: card.invoices.map((i) => ({
          ...i,
          sent_to_client: true,
          can_send: canSend,
          status,
          mail,
        })),
      });
    }),
  );
}

describe("project card: the letter with an invoice", () => {
  it("queued is said as queued, with no second claim of «sent»", async () => {
    projectWith({ state: "queued", reason: null });
    const panel = await documents();
    expect(
      (await within(panel).findAllByText("Письмо со счётом · Поставлено в отправку")).length,
    ).toBeGreaterThan(0);
    // строку «Отправлен клиенту» заменяет состояние письма (акт, где письма нет, говорит по-прежнему)
    const invoiceText = within(panel).queryAllByText(/^Отправлен клиенту/);
    expect(invoiceText).toHaveLength(1);
    expect(within(panel).queryByRole("button", { name: "Отправить ещё раз" })).toBeNull();
  });

  it("a refusal names the reason and offers one button that opens the «Отправка» window", async () => {
    projectWith({ state: "failed", reason: "mailbox_not_found" });
    const panel = await documents();
    const [state] = await within(panel).findAllByText(`Письмо со счётом · ${FAILED}`);
    expect(state).toBeVisible();
    expect(within(panel).queryByRole("button", { name: /Отправить повторно счёт/ })).toBeNull();
    const [again] = within(panel).getAllByRole("button", { name: "Отправить ещё раз" });
    if (!again) throw new Error("no resend button");
    fireEvent.click(again);
    expect(
      await screen.findByRole("dialog", { name: /Отправить счёт .* клиенту\?/ }),
    ).toBeInTheDocument();
  });

  it("no button where the server would not accept the send", async () => {
    projectWith({ state: "failed", reason: "refused" }, false);
    const panel = await documents();
    await within(panel).findAllByText(/Письмо со счётом · Не дошло/);
    expect(within(panel).queryByRole("button", { name: "Отправить ещё раз" })).toBeNull();
    expect(within(panel).getByTestId("invoice-send-who")).toBeVisible();
  });
});

describe("project card: what a refusal does not call for", () => {
  it("the day of the send stays beside the state", async () => {
    projectWith({ state: "sent", reason: null, queued_on: "2026-12-22" });
    const panel = await documents();
    expect(
      (
        await within(panel).findAllByText(
          "Письмо со счётом, 22.12.2026 · Принято почтовым сервером",
        )
      ).length,
    ).toBeGreaterThan(0);
  });

  it("a paid invoice keeps the fact and does not ask to send again", async () => {
    projectWith({ state: "failed", reason: "refused" }, true, "paid");
    const panel = await documents();
    await within(panel).findAllByText(/Письмо со счётом · Не дошло/);
    expect(within(panel).queryByRole("button", { name: "Отправить ещё раз" })).toBeNull();
    expect(
      within(panel).getAllByRole("button", { name: /Отправить повторно счёт/ }).length,
    ).toBeGreaterThan(0);
  });
});

describe("invoice sheet: the letter with an invoice", () => {
  beforeEach(() => {
    window.localStorage.setItem(MOCK_MAIL_REFUSED_KEY, "1");
  });

  it("shows the refusal and one «Отправить ещё раз»", async () => {
    server.use(
      http.get("*/eds/payments/:id", () =>
        HttpResponse.json({
          ...findInvoice(146),
          status: "issued",
          sent_to_client: true,
          can_send: true,
          can_confirm: false,
          can_issue: false,
          who_can: { invoice: [], pay: [] },
          mail: { state: "failed", reason: "mailbox_not_found" },
        }),
      ),
    );
    signIn("accountant@demo.example");
    renderAt("/eds/payments/146");
    expect(await screen.findByText(`Письмо со счётом · ${FAILED}`)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Отправить повторно" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Отправить ещё раз" }));
    expect(
      await screen.findByRole("dialog", { name: /Отправить счёт .* клиенту\?/ }),
    ).toBeInTheDocument();
  });
});

describe("договор по новой редакции шаблона", () => {
  it("нажатие ничего не отправляет: кнопка и сообщение говорят «подготовить» и «отправьте через окно»", async () => {
    const source = readProjects().find((p) => p.id === 111);
    if (!source) throw new Error("no project 111");
    const card = toCard(source, true);
    if (!card.contract) throw new Error("no contract");
    const signed = {
      ...card,
      contract: {
        ...card.contract,
        term: {
          state: "renews",
          rule: "Продлится сам",
          renewal: "auto",
          valid_from: "2026-01-10",
          valid_until: "2026-12-31",
          last_notice_date: "2026-12-01",
          notice_days: 30,
          renewals_count: 0,
          foreign: false,
          declined_by: "",
          declined_at: null,
          template_edition: 1,
          newer_edition: 2,
          confidentiality_years: null,
          trade_secret_indefinite: false,
          actions: ["send_new_edition"],
        },
      },
    };
    server.use(
      http.get("*/eds/projects/:ref", () => HttpResponse.json(signed)),
      http.post("*/eds/projects/:ref/contract", () => HttpResponse.json(signed)),
    );
    signIn("accountant@demo.example");
    renderAt(`/eds/projects/${encodeURIComponent(card.number)}`);
    fireEvent.click(
      await screen.findByRole("button", { name: "Подготовить договор по новой редакции" }),
    );
    expect(
      await screen.findByText(
        "Договор по новой редакции подготовлен. Отправьте его клиенту через окно «Отправка».",
      ),
    ).toBeInTheDocument();
  });
});
