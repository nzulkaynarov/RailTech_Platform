import { fireEvent, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { readQuotes, writeQuotes } from "../../../mocks/fixtures/approvals";
import { renderAt, setupApprovalTests, signIn } from "../../../test/approvalsKit";
import { server } from "../../../test/server";

// REVISE-BEFORE-SEND: одобренное, но не отправленное КП исправляется кнопкой «Исправить» (версия +1, без отзыва).
setupApprovalTests(1440);

const READY = `/eds/drafts/${encodeURIComponent("КП-2026/122")}`;

async function reviseButton() {
  return await screen.findByRole("button", { name: "Исправить" });
}

describe("Исправить до отправки", () => {
  it("одно нажатие, без окна: запрос несёт id КП и сразу открывает расчёт", async () => {
    let sent: unknown = null;
    server.use(
      http.post("*/erp/calc/:number/revise", async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({ quote: { version: 2 } });
      }),
    );
    signIn("manager@demo.example");
    renderAt(READY);
    fireEvent.click(await reviseButton());
    await waitFor(() => {
      expect(sent).toEqual({ quote_id: 502 });
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("уже отправленное КП: отказ словами уведомлением", async () => {
    server.use(
      http.post("*/erp/calc/:number/revise", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message:
              "КП уже отправлено клиенту: используйте «Отозвать и исправить». Обновите экран.",
            source: "erp",
            details: { reason: "quote_already_sent" },
          },
          { status: 409 },
        ),
      ),
    );
    signIn("manager@demo.example");
    renderAt(READY);
    fireEvent.click(await reviseButton());
    expect(await screen.findByText(/Не исправлено: КП уже отправлено клиенту/)).toBeInTheDocument();
  });

  it("без id КП ERP кнопка недоступна", async () => {
    writeQuotes(
      readQuotes().map((q) => (q.number === "КП-2026/122" ? { ...q, erp_quote_id: null } : q)),
    );
    signIn("manager@demo.example");
    renderAt(READY);
    expect(await reviseButton()).toBeDisabled();
  });

  it("ERP не разрешает (не одобрено, уже отправлено, нет права) — кнопки нет", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/122" ? { ...q, can_revise_before_send: false } : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(READY);
    await screen.findByRole("heading", { name: /КП-2026\/122|Одобрение/ });
    expect(screen.queryByRole("button", { name: "Исправить" })).toBeNull();
  });
});
