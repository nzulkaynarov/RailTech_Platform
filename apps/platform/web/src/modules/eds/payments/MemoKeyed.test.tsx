import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { readMemos, writeMemos } from "../../../mocks/fixtures/approvals";
import { server } from "../../../test/server";
import { renderAt, setupPaymentTests, signIn } from "../../../test/paymentsKit";

setupPaymentTests();

const FIRST = "60000000-0000-4000-8000-000000000015";
const SECOND = "60000000-0000-4000-8000-000000000099";
const FIRST_REASON = "Нет реквизитов получателя в приложенном счёте";
const SECOND_REASON = "Сумма не совпадает с договором аренды склада";
const AMOUNT = /Сумма оплаты/;

async function memoForm(number: RegExp) {
  await screen.findByRole("heading", { level: 1, name: number });
  return screen.findByRole("form", { name: "Оплата служебной записки" });
}

describe("Оплата записки: введённое остаётся у своей записки", () => {
  it("сумма и причина возврата не переходят в соседнюю записку", async () => {
    const memos = readMemos();
    const source = memos.find((m) => m.id === FIRST);
    if (!source) throw new Error("fixture");
    writeMemos([...memos, { ...source, id: SECOND, number: "СЗ-2026/099" }]);
    signIn("accountant@demo.example");
    const sent: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST")
        void request
          .clone()
          .text()
          .then((body) => sent.push(body));
    });
    const { router } = renderAt(`/eds/payments/${SECOND}`);
    const go = async (id: string, number: RegExp) => {
      await act(() => router.navigate(`/eds/payments/${id}`));
      return memoForm(number);
    };
    const own = within(await memoForm(/099/)).getByLabelText<HTMLInputElement>(AMOUNT).value;

    const first = await go(FIRST, /015/);
    fireEvent.change(within(first).getByLabelText(AMOUNT), { target: { value: "1250000" } });
    fireEvent.click(within(first).getByRole("button", { name: "Вернуть автору" }));
    fireEvent.change(within(first).getByLabelText("Причина возврата"), {
      target: { value: FIRST_REASON },
    });

    const second = await go(SECOND, /099/);
    expect(within(second).getByLabelText(AMOUNT)).toHaveValue(own);
    expect(within(second).queryByLabelText("Причина возврата")).toBeNull();
    fireEvent.click(within(second).getByRole("button", { name: "Вернуть автору" }));
    expect(within(second).getByLabelText("Причина возврата")).toHaveValue("");
    fireEvent.change(within(second).getByLabelText("Причина возврата"), {
      target: { value: SECOND_REASON },
    });
    fireEvent.click(within(second).getByRole("button", { name: "Вернуть записку" }));
    await waitFor(() => {
      expect(sent.join("\n")).toContain(SECOND_REASON);
    });
    expect(sent.join("\n")).not.toContain(FIRST_REASON);
    server.events.removeAllListeners();
  });
});
