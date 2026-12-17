import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import type { QuoteChannels } from "../../../shared/api/generated/model";
import { SendQuoteDialog } from "./SendQuoteDialog";

// Никаких подстановок получателя: нет контакта сделки — окно говорит «Получатель не выбран», «Отправить» недоступна.
const CHANNELS: QuoteChannels = {
  contact_name: null,
  company_id: 7,
  contact_id: null,
  telegram: false,
  cabinet: false,
  email: false,
  reasons: { telegram: "no_telegram", cabinet: "no_cabinet", email: "no_email" },
};

function open(channels: QuoteChannels, selected: ("telegram" | "email" | "cabinet")[]) {
  const onConfirm = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <SendQuoteDialog
          quote={{ id: "q1", number: "КП-2026/1", version: 1, channels }}
          channels={selected}
          open
          onConfirm={onConfirm}
          onCancel={() => undefined}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return onConfirm;
}

describe("Окно отправки КП: получатель не выбран", () => {
  it("нет контакта — «Получатель не выбран», «Отправить» недоступна, подстановок нет", () => {
    open(CHANNELS, ["email"]);
    expect(screen.getByText(/Получатель не выбран/)).toBeInTheDocument();
    expect(screen.queryByText("контакт клиента")).toBeNull();
    expect(screen.getByRole("button", { name: "Отправить" })).toBeDisabled();
  });

  it("ссылка «Отметить главный контакт» ведёт в карточку компании клиента, без компании ссылки нет", () => {
    open(CHANNELS, ["email"]);
    expect(screen.getByRole("link", { name: "Отметить главный контакт" })).toHaveAttribute(
      "href",
      "/crm/clients?partner=7&panel=open&tab=card",
    );
  });

  it("компания неизвестна — ссылки нет", () => {
    open({ ...CHANNELS, company_id: null }, ["email"]);
    expect(screen.queryByRole("link", { name: "Отметить главный контакт" })).toBeNull();
  });

  it("есть получатель — имя, «Отправить» доступна; Telegram — чаты компании в боте", () => {
    open({ ...CHANNELS, contact_name: "Бахтиёр Каримов" }, ["telegram"]);
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Бахтиёр Каримов")).toBeInTheDocument();
    expect(within(dialog).getByText("Telegram-бот: чаты компании")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Отправить" })).toBeEnabled();
  });
});
