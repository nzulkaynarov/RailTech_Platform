import { screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { readProjects, toCard } from "../../../mocks/fixtures/projects";
import { findInvoice } from "../../../mocks/fixtures/payments";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";
import { server } from "../../../test/server";

setupProjectTests();

/**
 * WAY-TAILS-1: the invoice actions are the server's answer. The section «Счета и оплаты» is open for both an issuer
 * (`finance.invoice`) and a payer (`finance.payment`), so the screen must not decide by the section.
 */
const WHO = [{ id: 7, name: "Вера Счетова" }];

function projectWith(canSend: boolean) {
  server.use(
    http.get("*/eds/projects/:ref", () => {
      const source = readProjects().find((p) => p.id === 97);
      if (!source) throw new Error("no project 97");
      const card = toCard(source, true);
      return HttpResponse.json({
        ...card,
        invoices: card.invoices.map((i) => ({ ...i, can_send: canSend })),
        who_can: { ...card.who_can, create_invoice: WHO },
      });
    }),
  );
}

function paymentWith(id: number, flags: Record<string, boolean>) {
  server.use(
    http.get("*/eds/payments/:id", () =>
      HttpResponse.json({
        ...findInvoice(id),
        ...flags,
        who_can: { invoice: WHO, pay: [{ id: 8, name: "Олег Оплатов" }] },
      }),
    ),
  );
}

async function documents(user: string) {
  signIn(user);
  renderAt(`/eds/projects/${encodeURIComponent("ПР-2026-097")}`);
  return screen.findByRole("region", { name: "Документы проекта" });
}

const SEND = /Отправить (клиенту|повторно)/;

describe("project card: sending an invoice", () => {
  it("a viewer the server allows sees the button and no explanation", async () => {
    projectWith(true);
    const panel = await documents("accountant@demo.example");
    expect(
      (await within(panel).findAllByRole("button", { name: /Отправить.*счёт/i })).length,
    ).toBeGreaterThan(0);
    expect(within(panel).queryByTestId("invoice-send-who")).toBeNull();
  });

  it("the section alone does not give the button, and the sentence names who sends", async () => {
    projectWith(false);
    const panel = await documents("accountant@demo.example");
    expect(await within(panel).findByTestId("invoice-send-who")).toHaveTextContent("Вера Счетова");
    expect(within(panel).queryByRole("button", { name: /Отправить.*счёт/i })).toBeNull();
  });

  it("a reader of the section gets no button and one phrase, with the card's names", async () => {
    projectWith(false);
    const panel = await documents("director@demo.example");
    await waitFor(() => {
      expect(within(panel).getByTestId("signing-why")).toHaveTextContent(
        "У вас нет возможности работать со счетами. Это могут: Вера Счетова.",
      );
    });
    expect(within(panel).queryByTestId("invoice-send-who")).toBeNull();
    expect(within(panel).queryByRole("button", { name: /Отправить.*счёт/i })).toBeNull();
    expect(within(panel).queryByRole("button", { name: "Выставить счёт…" })).toBeNull();
  });
});

describe("invoice card: actions", () => {
  it("an issued invoice with can_send shows «Отправить»", async () => {
    paymentWith(146, { can_send: true, can_confirm: false, can_issue: false });
    signIn("accountant@demo.example");
    renderAt("/eds/payments/146");
    expect(await screen.findByRole("button", { name: SEND })).toBeVisible();
    expect(screen.queryByTestId("invoice-send-who")).toBeNull();
  });

  it("without can_send the sentence names who sends and who confirms", async () => {
    paymentWith(146, { can_send: false, can_confirm: false, can_issue: false });
    signIn("accountant@demo.example");
    renderAt("/eds/payments/146");
    expect(await screen.findByTestId("invoice-send-who")).toHaveTextContent("Вера Счетова");
    expect(screen.queryByRole("button", { name: SEND })).toBeNull();
  });
});

describe("project card: the act the viewer cannot send", () => {
  it("names who sends it", async () => {
    server.use(
      http.get("*/eds/projects/:ref", () => {
        const source = readProjects().find((p) => p.act?.status === "issued");
        if (!source) throw new Error("no issued act in the fixtures");
        const card = toCard(source, true);
        return HttpResponse.json({
          ...card,
          act: card.act && { ...card.act, can_send: false, sent_to_client: false },
          who_can: { ...card.who_can, issue_act: WHO },
        });
      }),
    );
    const panel = await documents("accountant@demo.example");
    expect(within(panel).getByTestId("act-send-who")).toHaveTextContent(
      "Акт клиенту отправляют: Вера Счетова.",
    );
  });
});
