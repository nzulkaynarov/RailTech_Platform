import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { readQuotes, writeQuotes } from "../../../mocks/fixtures/approvals";
import { renderAt, setupApprovalTests, signIn } from "../../../test/approvalsKit";
import { server } from "../../../test/server";

// QUOTE-WITHDRAW-REVISE: отправленное КП, которое ждёт решения клиента, мы отзываем сами — «Отозвать и исправить».
setupApprovalTests(1440);

const SENT = `/eds/drafts/${encodeURIComponent("КП-2026/113")}`;

async function decisionCard() {
  const heading = await screen.findByRole("heading", { name: "Решение клиента" });
  const card = heading.closest(".ant-card");
  if (!(card instanceof HTMLElement)) throw new Error("нет карточки решения клиента");
  return card;
}

describe("Отозвать и исправить", () => {
  it("кнопка рядом с решением клиента; окно называет последствие и требует причину", async () => {
    signIn("manager@demo.example");
    renderAt(SENT);
    const card = await decisionCard();

    fireEvent.click(within(card).getByRole("button", { name: "Отозвать и исправить" }));
    const dialog = await screen.findByRole("dialog", { name: "Отозвать КП" });
    expect(
      within(dialog).getByText(
        "Ссылка клиента перестанет открываться, заявка вернётся в расчёт, откроется черновик новой версии. Письмо с PDF у клиента останется.",
      ),
    ).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Отозвать" }));
    expect(await within(dialog).findByText("Укажите причину")).toBeInTheDocument();
  });

  it("с причиной запрос уходит в расчёт заявки, открывается расчёт; карточка — «Отозвано нами»", async () => {
    signIn("manager@demo.example");
    renderAt(SENT);
    const card = await decisionCard();
    fireEvent.click(within(card).getByRole("button", { name: "Отозвать и исправить" }));
    const dialog = await screen.findByRole("dialog", { name: "Отозвать КП" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Причина" }), {
      target: { value: "Ошибка в цене второй позиции" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Отозвать" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Отозвать КП" })).toBeNull();
    });
    const stored = readQuotes().find((q) => q.number === "КП-2026/113");
    expect(stored?.client_decision?.state).toBe("withdrawn");
    expect(stored?.client_decision?.reason).toBe("Ошибка в цене второй позиции");
    expect(stored?.client_decision?.can_withdraw).toBe(false);
  });

  it("запрос несёт id КП из карточки: другую версию ERP отозвать не даст", async () => {
    let sent: unknown = null;
    server.use(
      http.post("*/erp/calc/:number/withdraw", async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json(
          {
            code: "CONFLICT",
            message: "КП уже не ждёт решения клиента.",
            source: "erp",
            details: { reason: "quote_not_awaiting_client" },
          },
          { status: 409 },
        );
      }),
    );
    signIn("manager@demo.example");
    renderAt(SENT);
    const card = await decisionCard();
    fireEvent.click(within(card).getByRole("button", { name: "Отозвать и исправить" }));
    const dialog = await screen.findByRole("dialog", { name: "Отозвать КП" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Причина" }), {
      target: { value: "Ошибка" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Отозвать" }));
    await within(dialog).findByText(/Не отозвано/);
    expect(sent).toEqual({ reason: "Ошибка", quote_id: 501 });
  });

  it("при отозванной ссылке кнопка остаётся", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.client_link
          ? { ...q, client_link: { ...q.client_link, state: "revoked", can_revoke: false } }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(SENT);
    const card = await decisionCard();
    expect(within(card).getByRole("button", { name: "Отозвать и исправить" })).toBeVisible();
    expect(screen.getByText(/Ссылка отозвана: клиент по ней ничего не откроет/)).toBeVisible();
  });

  it("без id КП ERP кнопка недоступна: отзывать нечего", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.client_decision
          ? { ...q, client_decision: { ...q.client_decision, erp_quote_id: null } }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(SENT);
    const card = await decisionCard();
    expect(within(card).getByRole("button", { name: "Отозвать и исправить" })).toBeDisabled();
  });

  it("отказ сервера — словами в окне, окно остаётся", async () => {
    server.use(
      http.post("*/erp/calc/:number/withdraw", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message:
              "КП уже не ждёт решения клиента: оно принято, отклонено, закрыто или заменено новой версией. Обновите экран.",
            source: "erp",
            details: { reason: "quote_not_awaiting_client" },
          },
          { status: 409 },
        ),
      ),
    );
    signIn("manager@demo.example");
    renderAt(SENT);
    const card = await decisionCard();
    fireEvent.click(within(card).getByRole("button", { name: "Отозвать и исправить" }));
    const dialog = await screen.findByRole("dialog", { name: "Отозвать КП" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Причина" }), {
      target: { value: "Ошибка" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Отозвать" }));

    expect(
      await within(dialog).findByText(/Не отозвано: КП уже не ждёт решения клиента/),
    ).toBeInTheDocument();
  });

  it("без права кнопки нет", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.client_decision
          ? { ...q, client_decision: { ...q.client_decision, can_withdraw: false } }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(SENT);
    const card = await decisionCard();
    expect(within(card).queryByRole("button", { name: "Отозвать и исправить" })).toBeNull();
  });
});
