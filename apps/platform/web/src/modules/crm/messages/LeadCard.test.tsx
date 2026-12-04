import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { AppProviders } from "../../../app/providers";
import { readMessages, resetMessages } from "../../../mocks/fixtures/messages";
import type { ConversationCard } from "../../../shared/api/generated/model";
import { setupBotTests } from "../../../test/botKit";
import { LeadCard } from "./LeadCard";

setupBotTests();

function show(card: ConversationCard): void {
  render(
    <AppProviders>
      <MemoryRouter>
        <LeadCard card={card} />
      </MemoryRouter>
    </AppProviders>,
  );
}

function base(): ConversationCard {
  resetMessages();
  const found = readMessages().leads.find((item) => item.card.lead === "L-2081");
  if (!found) throw new Error("нет лида L-2081 в фикстурах");
  return { ...found.card, consent_given_at: null };
}

describe("основание обработки в карточке = решение CRM (reply_via)", () => {
  it("ответ уйдёт письмом — «не нужно», а не «писать клиенту нельзя»", () => {
    show({ ...base(), reply_via: "email", reply_blocked: null });
    expect(screen.getByText("Основание обработки")).toBeVisible();
    expect(screen.getByText("не нужно — клиент написал сам, ответ уйдёт письмом")).toBeVisible();
    expect(screen.queryByText(/писать клиенту нельзя/)).toBeNull();
  });

  it("ответ уйдёт в кабинет — «не нужно»", () => {
    show({ ...base(), reply_via: "cabinet", reply_blocked: null });
    expect(screen.getByText("не нужно — ответ уйдёт в кабинет")).toBeVisible();
  });

  it("отвечать некуда — «нет — писать клиенту нельзя»", () => {
    show({ ...base(), reply_via: null, reply_blocked: "no_email_consent" });
    expect(screen.getByText("нет — писать клиенту нельзя")).toBeVisible();
  });

  it("основание записано — дата, независимо от канала", () => {
    show({ ...base(), reply_via: "email", consent_given_at: "2026-12-01T10:00:00Z" });
    expect(screen.getByText(/^есть, /)).toBeVisible();
  });
});

describe("лид из письма в карточке диалога", () => {
  it("запрос — тема и «Открыть письмо» со ссылкой на письмо, не текст", () => {
    show(base());
    expect(screen.getByText(/Нужен прайс на задвижки/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Открыть письмо" })).toHaveAttribute(
      "href",
      "/eds/mail/18",
    );
  });
});
