import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { readQuotes, writeQuotes } from "../../../mocks/fixtures/approvals";
import { renderAt, setupApprovalTests, signIn } from "../../../test/approvalsKit";
import { confirmDialog } from "../../../test/confirmDialog";

// ДК-1: ссылка клиента на КП в Кабинете — состояние, кому ушла, открывал ли; «Отозвать ссылку» — у того, кто отправляет КП.
setupApprovalTests(1440);

const APPROVED = `/eds/drafts/${encodeURIComponent("КП-2026/113")}`;

async function linkCard() {
  const heading = await screen.findByRole("heading", { name: "Ссылка клиента на документ" });
  const card = heading.closest(".ant-card");
  if (!(card instanceof HTMLElement)) throw new Error("нет карточки ссылки клиента");
  return card;
}

describe("Ссылка клиента на КП", () => {
  it("менеджер видит срок, получателя и открытие, отзывает ссылку после подтверждения", async () => {
    signIn("manager@demo.example");
    renderAt(APPROVED);

    const card = await linkCard();
    expect(within(card).getByText("Ссылка действует до 27.12.2026.")).toBeVisible();
    expect(within(card).getByText("Получатель — a***@demo-put.example.")).toBeVisible();
    expect(within(card).getByText(/Клиент открывал: /)).toBeVisible();

    fireEvent.click(within(card).getByRole("button", { name: "Отозвать ссылку" }));
    expect(
      await screen.findByRole("dialog", { name: "Отозвать ссылку на КП?" }),
    ).toBeInTheDocument();
    await confirmDialog();

    expect(
      await within(card).findByText(/Ссылка отозвана: клиент по ней ничего не откроет/),
    ).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Отозвать ссылку" })).toBeNull();
  });

  it("после отзыва в блоке стоит «Отправить повторно» и открывает окно «Отправка»", async () => {
    signIn("manager@demo.example");
    renderAt(APPROVED);
    const card = await linkCard();
    expect(within(card).queryByRole("button", { name: "Отправить повторно" })).toBeNull();

    fireEvent.click(within(card).getByRole("button", { name: "Отозвать ссылку" }));
    await confirmDialog();
    fireEvent.click(await within(card).findByRole("button", { name: "Отправить повторно" }));

    // jsdom gives both dialogs the same label id, so the window is found by its title
    expect(
      await screen.findByText(/Отправить КП-2026\/113 \(версия 1\) клиенту/),
    ).toBeInTheDocument();
  });

  it("после отзыва повторная отправка — одна, в блоке, и она главная на карточке", async () => {
    signIn("manager@demo.example");
    renderAt(APPROVED);
    const card = await linkCard();
    fireEvent.click(within(card).getByRole("button", { name: "Отозвать ссылку" }));
    await confirmDialog();

    const again = await within(card).findByRole("button", { name: "Отправить повторно" });

    expect(again).toHaveClass("ant-btn-primary");
    expect(screen.getByRole("button", { name: "Клиент принял" })).not.toHaveClass(
      "ant-btn-primary",
    );
    expect(screen.queryByRole("button", { name: /^Отправить повторно: / })).toBeNull();
  });

  it("у контакта нет e-mail: повторной отправки нет, блок говорит почему и куда идти", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.client_link && q.channels && q.delivery
          ? {
              ...q,
              client_link: { ...q.client_link, state: "revoked", can_revoke: false },
              channels: {
                ...q.channels,
                company_id: q.channels.company_id ?? 1,
                email: false,
                reasons: { ...q.channels.reasons, email: "no_email" },
              },
              delivery: {
                ...q.delivery,
                lines: q.delivery.lines.map((line) => ({ ...line, can_send: false })),
              },
            }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(APPROVED);

    const card = await linkCard();

    expect(within(card).getByText(/только письмом, а у контакта клиента нет e-mail/)).toBeVisible();
    expect(within(card).getByRole("link", { name: "Добавить e-mail" })).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Отправить повторно" })).toBeNull();
  });

  // the ordinary quote: the letter is delivered, so there is nothing to send until the link is dead
  it("письмо доставлено: окно отзыва всё равно обещает новую ссылку — кнопка появится после отзыва", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.delivery
          ? {
              ...q,
              delivery: {
                ...q.delivery,
                lines: q.delivery.lines.map((line) =>
                  line.channel === "email"
                    ? { ...line, status: "sent", reason: null, can_send: false }
                    : line,
                ),
              },
            }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(APPROVED);
    const card = await linkCard();

    fireEvent.click(within(card).getByRole("button", { name: "Отозвать ссылку" }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("даст новую ссылку");
    expect(dialog).not.toHaveTextContent("отправить будет нельзя");
  });

  it("ссылка отозвана, почта компании не настроена: одна причина, без «повторно не отправляется»", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.client_link && q.channels && q.delivery
          ? {
              ...q,
              client_link: { ...q.client_link, state: "revoked", can_revoke: false },
              channels: {
                ...q.channels,
                email: false,
                reasons: { ...q.channels.reasons, email: "mail_not_configured" },
              },
              delivery: {
                ...q.delivery,
                lines: q.delivery.lines.map((line) => ({ ...line, can_send: false })),
              },
            }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(APPROVED);

    const card = await linkCard();

    expect(within(card).getByText(/а письмо отправить нельзя/)).toBeVisible();
    expect(within(card).queryByText(/повторно не отправляется/)).toBeNull();
  });

  it("отказ в подтверждении ничего не отзывает", async () => {
    signIn("manager@demo.example");
    renderAt(APPROVED);
    const card = await linkCard();

    fireEvent.click(within(card).getByRole("button", { name: "Отозвать ссылку" }));
    fireEvent.click(await screen.findByRole("button", { name: "Отмена" }));

    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(readQuotes().find((q) => q.number === "КП-2026/113")?.client_link?.state).toBe("active");
    expect(within(card).getByText("Ссылка действует до 27.12.2026.")).toBeVisible();
  });

  it("отозванная ссылка не предлагает отзыв ещё раз", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.client_link
          ? { ...q, client_link: { ...q.client_link, state: "revoked", can_revoke: false } }
          : q,
      ),
    );
    signIn("director@demo.example");
    renderAt(APPROVED);

    const card = await linkCard();

    expect(within(card).getByText(/Ссылка отозвана/)).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Отозвать ссылку" })).toBeNull();
  });

  it("живая ссылка без срока не говорит «Ссылки нет»", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.client_link
          ? { ...q, client_link: { ...q.client_link, state: "active", expires_at: null } }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(APPROVED);

    const card = await linkCard();

    expect(within(card).getByText("Ссылка действует.")).toBeVisible();
    expect(within(card).queryByText("Ссылки нет.")).toBeNull();
  });

  it("ссылка заменённой версии называет причину и не предлагает отзыв", async () => {
    writeQuotes(
      readQuotes().map((q) =>
        q.number === "КП-2026/113" && q.client_link
          ? { ...q, client_link: { ...q.client_link, state: "superseded", can_revoke: false } }
          : q,
      ),
    );
    signIn("manager@demo.example");
    renderAt(APPROVED);

    const card = await linkCard();

    expect(within(card).getByText(/Есть более новая версия КП/)).toBeVisible();
    expect(within(card).queryByRole("button")).toBeNull();
  });

  it("у КП, которое клиенту ещё не уходило, карточки ссылки нет", async () => {
    signIn("director@demo.example");
    renderAt(`/eds/drafts/${encodeURIComponent("КП-2026/117")}`);

    await screen.findByRole("heading", { name: /КП-2026\/117/ });
    expect(screen.queryByRole("heading", { name: "Ссылка клиента на документ" })).toBeNull();
  });
});
