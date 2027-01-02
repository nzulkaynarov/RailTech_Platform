import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import type { ProjectAwaiting } from "../../../shared/api/generated/model";
import { readProjects, toCard } from "../../../mocks/fixtures/projects";
import ru from "../../../shared/i18n/ru/projects.json";
import { server } from "../../../test/server";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

type Step = ProjectAwaiting["waits_for"] | null;
type State = keyof typeof ru.contract.state;

/**
 * CONTRACT-TURN-2: every contract state by every kind of our signature, as ERP answers it (`refusal` and `waits` are the
 * table of `crm/tests/test_contract_signed_by_us_offer.py`). «none × signed» is unreachable there, «cancelled» has no
 * contract block.
 */
const CELLS: readonly {
  cell: string;
  status: "project" | "client_agreed" | "issued_at_operator" | "signed" | "rejected";
  sent: boolean;
  /** our signature: none, from the company before sending (no code), from the EDS route (with a code) */
  ours: "none" | "no_code" | "code";
  refusal: string;
  ourTurn?: "answer_remarks";
  button: boolean;
  text: State;
  waits: Step;
}[] = [
  {
    cell: "none, not sent",
    status: "project",
    sent: false,
    ours: "none",
    refusal: "",
    button: true,
    text: "project",
    waits: "send_to_client",
  },
  {
    cell: "none, sent",
    status: "project",
    sent: true,
    ours: "none",
    refusal: "",
    button: true,
    text: "atClient",
    waits: "client",
  },
  {
    cell: "none, remarks",
    status: "project",
    sent: true,
    ours: "none",
    refusal: "CONTRACT_REMARK_OPEN",
    ourTurn: "answer_remarks",
    button: false,
    text: "remarksOurs",
    waits: "answer_remarks",
  },
  {
    cell: "none, agreed",
    status: "client_agreed",
    sent: true,
    ours: "none",
    refusal: "",
    button: true,
    text: "client_agreed",
    waits: "request_signing",
  },
  {
    cell: "none, at operator",
    status: "issued_at_operator",
    sent: true,
    ours: "none",
    refusal: "",
    button: true,
    text: "issued_at_operator",
    waits: "request_signing",
  },
  {
    cell: "none, rejected",
    status: "rejected",
    sent: true,
    ours: "none",
    refusal: "ALREADY_SIGNED",
    button: false,
    text: "rejected",
    waits: null,
  },
  {
    cell: "no code, not sent",
    status: "project",
    sent: false,
    ours: "no_code",
    refusal: "",
    button: true,
    text: "project",
    waits: "send_to_client",
  },
  {
    cell: "no code, sent",
    status: "project",
    sent: true,
    ours: "no_code",
    refusal: "SIGNED_BY_US",
    button: false,
    text: "atClient",
    waits: "client",
  },
  {
    cell: "no code, remarks",
    status: "project",
    sent: true,
    ours: "no_code",
    refusal: "CONTRACT_REMARK_OPEN",
    ourTurn: "answer_remarks",
    button: false,
    text: "remarksOurs",
    waits: "answer_remarks",
  },
  {
    cell: "no code, agreed",
    status: "client_agreed",
    sent: true,
    ours: "no_code",
    refusal: "SIGNED_BY_US",
    button: false,
    text: "agreedSignedOurs",
    waits: "mark_signed",
  },
  {
    cell: "no code, at operator",
    status: "issued_at_operator",
    sent: true,
    ours: "no_code",
    refusal: "SIGNED_BY_US",
    button: false,
    text: "agreedSignedOurs",
    waits: "mark_signed",
  },
  {
    cell: "no code, signed",
    status: "signed",
    sent: true,
    ours: "no_code",
    refusal: "ALREADY_SIGNED",
    button: false,
    text: "signed",
    waits: null,
  },
  {
    cell: "no code, rejected",
    status: "rejected",
    sent: true,
    ours: "no_code",
    refusal: "ALREADY_SIGNED",
    button: false,
    text: "rejected",
    waits: null,
  },
  {
    cell: "code, not sent",
    status: "project",
    sent: false,
    ours: "code",
    refusal: "ALREADY_SIGNED",
    button: false,
    text: "projectSigned",
    waits: "send_to_client",
  },
  {
    cell: "code, sent",
    status: "project",
    sent: true,
    ours: "code",
    refusal: "ALREADY_SIGNED",
    button: false,
    text: "atClientSigned",
    waits: "client",
  },
  {
    cell: "code, remarks",
    status: "project",
    sent: true,
    ours: "code",
    refusal: "ALREADY_SIGNED",
    ourTurn: "answer_remarks",
    button: false,
    text: "remarksOurs",
    waits: "answer_remarks",
  },
  {
    cell: "code, agreed",
    status: "client_agreed",
    sent: true,
    ours: "code",
    refusal: "ALREADY_SIGNED",
    button: false,
    text: "agreedSignedOurs",
    waits: "mark_signed",
  },
  {
    cell: "code, at operator",
    status: "issued_at_operator",
    sent: true,
    ours: "code",
    refusal: "ALREADY_SIGNED",
    button: false,
    text: "agreedSignedOurs",
    waits: "mark_signed",
  },
  {
    cell: "code, signed",
    status: "signed",
    sent: true,
    ours: "code",
    refusal: "ALREADY_SIGNED",
    button: false,
    text: "signed",
    waits: null,
  },
  {
    cell: "code, rejected",
    status: "rejected",
    sent: true,
    ours: "code",
    refusal: "ALREADY_SIGNED",
    button: false,
    text: "rejected",
    waits: null,
  },
];

describe("Договор: «На подпись», слова блока и шапки при нашей подписи и без неё", () => {
  it.each(CELLS)("$cell", async (c) => {
    signIn("accountant@demo.example");
    const project = readProjects().find((p) => p.contract);
    if (!project) throw new Error("no project with a contract in the mocks");
    const card = toCard(project, true);
    if (!card.contract) throw new Error("no contract on the card");
    const contract = {
      ...card.contract,
      status: c.status,
      sent_to_client: c.sent,
      client_reachable: true,
      returned: false,
      signed_by_us: c.ours !== "none",
      signing_state: c.ours === "code" ? ("signed" as const) : null,
      signing_signer: "",
      can_request_signing: c.refusal === "",
      signing_refusal: c.refusal,
      our_turn: c.ourTurn ?? null,
      agreed_remark: null,
      remark: null,
      send_blocker: null,
    };
    const awaiting = c.waits ? { waits_for: c.waits, who: [], block: null } : null;
    server.use(
      http.get("*/eds/projects/:ref", () => HttpResponse.json({ ...card, contract, awaiting })),
    );
    renderAt(`/eds/projects/${encodeURIComponent(card.number)}`);

    const documents = await screen.findByRole("region", { name: "Документы проекта" });
    // the signer's name is not sent in these cells, so the word of the state stands without it
    expect(await within(documents).findByText(ru.contract.state[c.text])).toBeVisible();
    expect(within(documents).queryAllByRole("button", { name: "На подпись" })).toHaveLength(
      c.button ? 1 : 0,
    );
    const header = c.waits ? ru.card.awaiting.step[c.waits] : null;
    if (header) expect(screen.getByText(header)).toBeVisible();
    else expect(screen.queryByText(/^Ждём:/)).toBeNull();
  });
});
