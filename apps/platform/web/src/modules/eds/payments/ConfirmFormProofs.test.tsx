import { focusManager } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  companyToday,
  findInvoice,
  readInvoices,
  writeInvoices,
} from "../../../mocks/fixtures/payments";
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

/** Клиент прислал ещё поручение: карточка перечитывается при возврате во вкладку. */
async function arrives(form: HTMLElement, next: PaymentProof) {
  withProofs(...(readInvoices().find((card) => card.id === 142)?.proofs ?? []), next);
  focusManager.setFocused(false);
  focusManager.setFocused(true);
  await within(form).findByRole("radio", { name: new RegExp(next.original_name) });
}

/** Строки окна подтверждения, пробелы разрядов — обычные. */
const windowLines = () =>
  Array.from(document.querySelectorAll(".ant-modal-confirm-content div[data-line]")).map((line) =>
    line.textContent.replace(/\s/g, " "),
  );

const today = companyToday().split("-").reverse().join(".");

const submitButton = (form: HTMLElement) =>
  within(form).getByRole("button", { name: /^Подтвердить (частичную )?оплату$/ });
const radio = (form: HTMLElement, name: RegExp) => within(form).getByRole("radio", { name });

describe("Подтвердить оплату: платёжка клиента на проверке", () => {
  it("у единственной платёжки в выборе — файл, сумма клиента и день; без суммы так и сказано", async () => {
    withProofs(proof(1, "a.pdf", "112000000.00"));
    const form = await openForm();
    const group = within(form).getByRole("radiogroup", { name: "Платёжное поручение" });
    expect(radio(group, /^a\.pdf · 112\s000\s000\sсум · 27\.10\.2026$/)).toBeChecked();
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

  it("два поручения с одной и той же суммой — ничего не подставлено", async () => {
    withProofs(proof(1, "a.pdf", "112000000.00"), proof(2, "b.pdf", "112000000.00"));
    const form = await openForm();

    expect(radio(form, /a\.pdf/)).not.toBeChecked();
    expect(radio(form, /b\.pdf/)).not.toBeChecked();
    expect(submitButton(form)).toBeDisabled();
  });

  it("у единственного поручения другая сумма — не подставлено; ввели его сумму — подставлено", async () => {
    withProofs(proof(1, "a.pdf", "1000000.00"));
    const form = await openForm();
    expect(radio(form, /a\.pdf/)).not.toBeChecked();
    expect(submitButton(form)).toBeDisabled();

    fireEvent.change(within(form).getByLabelText(/Сумма по выписке/), {
      target: { value: "1 000 000" },
    });

    expect(radio(form, /a\.pdf/)).toBeChecked();
    expect(submitButton(form)).toBeEnabled();
  });

  it("поручение пришло, пока открыто окно подтверждения: уходит то, что было при нажатии, и человек выбирает", async () => {
    const bodies = sentBodies();
    const form = await openForm();
    const amount = within(form).getByLabelText(/Сумма по выписке/);
    fireEvent.change(amount, { target: { value: "1000000" } });
    fireEvent.click(submitButton(form));
    await arrives(form, proof(1, "late.pdf", null));
    await confirmDialog();

    expect(await within(form).findByText(/клиент прислал платёжное поручение/)).toBeVisible();
    expect(await bodies[0]).not.toHaveProperty("proof_id");
    expect(await bodies[0]).not.toHaveProperty("other_payment");
    expect(radio(form, /late\.pdf/)).not.toBeChecked();
    expect(submitButton(form)).toBeDisabled();
    expect(amount).toHaveValue("1000000");
    expect(findInvoice(142)?.payments).toHaveLength(0);
  });

  it("названное в окне подтверждения и уходит, даже если пока оно открыто пришло ещё поручение", async () => {
    const bodies = sentBodies();
    withProofs(proof(1, "a.pdf", "112000000.00"));
    const form = await openForm();
    fireEvent.click(submitButton(form));
    await arrives(form, proof(2, "b.pdf", "112000000.00"));
    await confirmDialog();

    await waitFor(() => {
      expect(bodies).toHaveLength(1);
    });
    expect(await bodies[0]).toMatchObject({ proof_id: 1 });
  });

  it("выбранное человеком остаётся, когда приходит поручение с суммой остатка: уходит выбранное", async () => {
    const bodies = sentBodies();
    withProofs(proof(1, "a.pdf", null), proof(2, "c.pdf", null));
    const form = await openForm();
    fireEvent.click(radio(form, /a\.pdf/));

    await arrives(form, proof(3, "b.pdf", "112000000.00"));
    expect(radio(form, /a\.pdf/)).toBeChecked();
    fireEvent.click(submitButton(form));
    await confirmDialog();

    await waitFor(() => {
      expect(bodies).toHaveLength(1);
    });
    expect(await bodies[0]).toMatchObject({ proof_id: 1 });
  });

  it("подставленное системой снимается, когда список поручений изменился", async () => {
    withProofs(proof(1, "a.pdf", null));
    const form = await openForm();
    expect(radio(form, /a\.pdf/)).toBeChecked();

    await arrives(form, proof(2, "b.pdf", "112000000.00"));

    expect(radio(form, /a\.pdf/)).not.toBeChecked();
    expect(radio(form, /b\.pdf/)).not.toBeChecked();
    expect(submitButton(form)).toBeDisabled();
  });

  describe("окно подтверждения", () => {
    const recorded = (amount: string) => `${amount} сум · поступление ${today}`;

    async function press(form: HTMLElement, amount?: string) {
      if (amount !== undefined) {
        fireEvent.change(within(form).getByLabelText(/Сумма по выписке/), {
          target: { value: amount },
        });
      }
      fireEvent.click(submitButton(form));
      await waitFor(() => {
        expect(windowLines()).not.toEqual([]);
      });
    }

    it("сумма поручения не та, что записывается: названы обе, нажать можно", async () => {
      const bodies = sentBodies();
      withProofs(proof(1, "a.pdf", "100000.00"));
      const form = await openForm();
      fireEvent.click(radio(form, /a\.pdf/));
      await press(form, "448000");

      expect(windowLines()).toEqual([
        recorded("448 000"),
        "Поручение: a.pdf",
        "В поручении 100 000 сум, а записывается 448 000 сум.",
      ]);
      await confirmDialog();
      await waitFor(() => {
        expect(bodies).toHaveLength(1);
      });
      expect(await bodies[0]).toMatchObject({ amount: "448000.00", proof_id: 1 });
    });

    it.each([
      ["сумма совпадает", "112000000.00"],
      ["сумма в поручении не названа", null],
    ])("%s: сумма, дата и поручение без предупреждения", async (_what, claimed) => {
      withProofs(proof(1, "a.pdf", claimed));
      const form = await openForm();
      await press(form);

      expect(windowLines()).toEqual([recorded("112 000 000"), "Поручение: a.pdf"]);
    });

    it("«Другой платёж»", async () => {
      withProofs(proof(1, "a.pdf", "100000.00"));
      const form = await openForm();
      fireEvent.click(radio(form, /Другой платёж/));
      await press(form);

      expect(windowLines()).toEqual([recorded("112 000 000"), "Другой платёж"]);
    });

    it("поручений нет: сумма и дата", async () => {
      const form = await openForm();
      await press(form);

      expect(windowLines()).toEqual([recorded("112 000 000")]);
    });

    it("частичная оплата", async () => {
      const form = await openForm();
      await press(form, "1 000 000,50");

      expect(windowLines()).toEqual([recorded("1 000 000,50")]);
    });

    it("карточку перечитали, пока окно открыто: окно и запрос — прежние", async () => {
      const bodies = sentBodies();
      withProofs(proof(1, "a.pdf", "112000000.00"));
      const form = await openForm();
      await press(form);
      const before = windowLines();

      writeInvoices(
        readInvoices().map((card) =>
          card.id === 142 ? { ...card, proofs: [proof(1, "renamed.pdf", "5.00")] } : card,
        ),
      );
      focusManager.setFocused(false);
      focusManager.setFocused(true);
      await within(form).findByRole("radio", { name: /renamed\.pdf/ });

      expect(windowLines()).toEqual(before);
      await confirmDialog();
      await waitFor(() => {
        expect(bodies).toHaveLength(1);
      });
      expect(await bodies[0]).toMatchObject({ amount: "112000000.00", proof_id: 1 });
    });
  });
});
