import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { findInvoice, readInvoices, writeInvoices } from "../../../mocks/fixtures/payments";
import type { PaymentProof } from "../../../shared/api/generated/model";
import { confirmDialog } from "../../../test/confirmDialog";
import { renderAt, setupPaymentTests, signIn } from "../../../test/paymentsKit";
import { decisionEl } from "../../../test/panel";
import { server } from "../../../test/server";

setupPaymentTests();

/** PAY-LINK-1: платёж не проходит мимо платёжки клиента молча. */

const proof = (id: number, name: string, claimed: string | null): PaymentProof => ({
  id,
  source: "CABINET",
  status: "PENDING",
  original_name: name,
  claimed_amount: claimed,
  claimed_date: null,
  note: "",
  received_at: "2026-10-27T15:00:00Z",
  recorded_by: null,
  payment_id: null,
});

const withProofs = (...proofs: PaymentProof[]) => {
  writeInvoices(readInvoices().map((card) => (card.id === 142 ? { ...card, proofs } : card)));
};

async function openForm() {
  signIn("accountant@demo.example");
  renderAt("/eds/payments/142");
  const center = await decisionEl();
  return within(center).findByRole("form", { name: "Подтверждение оплаты" });
}

/** Тела запросов «Подтвердить оплату». */
function sentBodies() {
  const bodies: Promise<Record<string, unknown>>[] = [];
  server.events.on("request:start", ({ request }) => {
    if (request.method === "POST" && request.url.endsWith("/confirm")) {
      bodies.push(request.clone().json() as Promise<Record<string, unknown>>);
    }
  });
  return bodies;
}

const submitButton = (form: HTMLElement) =>
  within(form).getByRole("button", { name: /^Подтвердить (частичную )?оплату$/ });
const radio = (form: HTMLElement, name: RegExp) => within(form).getByRole("radio", { name });

describe("Подтвердить оплату: платёжка клиента на проверке", () => {
  it("у единственной платёжки в выборе — файл, сумма клиента и день; без суммы так и сказано", async () => {
    withProofs(proof(1, "a.pdf", "40000000.00"));
    const form = await openForm();
    const group = within(form).getByRole("radiogroup", { name: "Платёжное поручение" });
    expect(radio(group, /^a\.pdf · 40\s000\s000\sсум · 27\.10\.2026$/)).toBeChecked();
  });

  it("сумма не названа — вариант это говорит", async () => {
    withProofs(proof(1, "a.pdf", null));
    const form = await openForm();
    expect(radio(form, /^a\.pdf · сумма не указана · 27\.10\.2026$/)).toBeChecked();
  });

  it("из нескольких выбрана та, чья сумма совпадает; сменили сумму — выбирает человек", async () => {
    withProofs(proof(1, "a.pdf", "40000000.00"), proof(2, "b.pdf", "112000000.00"));
    const form = await openForm();

    expect(radio(form, /b\.pdf/)).toBeChecked();
    fireEvent.change(within(form).getByLabelText(/Сумма по выписке/), {
      target: { value: "50000000" },
    });

    expect(radio(form, /a\.pdf/)).not.toBeChecked();
    expect(radio(form, /b\.pdf/)).not.toBeChecked();
    expect(submitButton(form)).toBeDisabled();
    expect(submitButton(form)).toHaveAccessibleDescription(/Выберите платёжное поручение/);
  });

  it("несколько без однозначной суммы — ничего не подставлено; выбранная уходит в запрос", async () => {
    const bodies = sentBodies();
    withProofs(proof(1, "a.pdf", null), proof(2, "b.pdf", null));
    const form = await openForm();
    expect(submitButton(form)).toBeDisabled();

    fireEvent.click(radio(form, /a\.pdf/));
    fireEvent.click(submitButton(form));
    await confirmDialog();

    await waitFor(() => {
      expect(bodies).toHaveLength(1);
    });
    const body = await bodies[0];
    expect(body).toMatchObject({ proof_id: 1 });
    expect(body).not.toHaveProperty("other_payment");
  });

  it("«Другой платёж» — явный выбор: уходит признаком, платёжка остаётся ждать", async () => {
    const bodies = sentBodies();
    withProofs(proof(1, "a.pdf", "112000000.00"));
    const form = await openForm();
    expect(radio(form, /a\.pdf/)).toBeChecked();

    fireEvent.click(radio(form, /Другой платёж/));
    fireEvent.change(within(form).getByLabelText(/Сумма по выписке/), {
      target: { value: "1000000" },
    });
    fireEvent.click(submitButton(form));
    await confirmDialog();

    expect(await screen.findByText(/Частичная оплата подтверждена/)).toBeVisible();
    const body = await bodies[0];
    expect(body).toMatchObject({ other_payment: true });
    expect(body).not.toHaveProperty("proof_id");
    expect(findInvoice(142)?.proofs[0]?.status).toBe("PENDING");
  });

  it("платёжка пришла, пока форма открыта: отказ словами, выбор появляется, введённое остаётся", async () => {
    const form = await openForm();
    const amount = within(form).getByLabelText(/Сумма по выписке/);
    fireEvent.change(amount, { target: { value: "1000000" } });
    withProofs(proof(1, "a.pdf", null));

    fireEvent.click(submitButton(form));
    await confirmDialog();

    expect(await within(form).findByText(/клиент прислал платёжное поручение/)).toBeVisible();
    await waitFor(() => {
      expect(radio(form, /a\.pdf/)).toBeChecked();
    });
    expect(amount).toHaveValue("1000000");
    expect(findInvoice(142)?.payments).toHaveLength(0);
  });
});
