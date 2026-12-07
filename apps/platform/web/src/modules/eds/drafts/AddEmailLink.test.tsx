import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import type { QuoteChannels } from "../../../shared/api/generated/model";
import "../../../shared/i18n";
import { AddEmailLink } from "./AddEmailLink";

function show(channels: Partial<QuoteChannels> | null) {
  render(
    <MemoryRouter>
      <AddEmailLink channels={channels as QuoteChannels | null} />
    </MemoryRouter>,
  );
}

describe("«Добавить e-mail» на КП (R3)", () => {
  it("ведёт в карточку контрагента с формой контакта, а не в список", () => {
    show({ company_id: 7, contact_id: 12 });
    expect(screen.getByRole("link")).toHaveAttribute(
      "href",
      "/crm/clients?partner=7&contact=12&panel=open&tab=card",
    );
  });

  it("без контакта открывает карточку контрагента", () => {
    show({ company_id: 7, contact_id: null });
    expect(screen.getByRole("link")).toHaveAttribute(
      "href",
      "/crm/clients?partner=7&panel=open&tab=card",
    );
  });

  it("без компании ссылки нет", () => {
    show({ company_id: null });
    expect(screen.queryByRole("link")).toBeNull();
  });
});
