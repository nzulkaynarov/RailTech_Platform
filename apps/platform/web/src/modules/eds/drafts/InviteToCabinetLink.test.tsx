import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { AuthContext } from "../../../app/auth/useAuth";
import type { Me, QuoteChannels } from "../../../shared/api/generated/model";
import "../../../shared/i18n";
import { InviteToCabinetLink } from "./InviteToCabinetLink";

const meWith = (level: "full" | "read" | null) =>
  ({ resources: level ? { "crm.clients": level } : {} }) as unknown as Me;

const CHANNELS = {
  company_id: 7,
  contact_id: 12,
  cabinet: false,
  reasons: { telegram: null, cabinet: "no_cabinet", email: null },
} as unknown as QuoteChannels;

function show(channels: QuoteChannels | null, me: Me | null = meWith("full")) {
  render(
    <AuthContext.Provider value={me ? { me, mustChangePassword: false } : null}>
      <MemoryRouter>
        <InviteToCabinetLink channels={channels} />
      </MemoryRouter>
    </AuthContext.Provider>,
  );
}

describe("«Пригласить в Кабинет» на КП (CLIENT-TRUTH-2)", () => {
  it("e-mail есть, в кабинете нет, право есть: ссылка в карточку клиента", () => {
    show(CHANNELS);
    expect(screen.getByRole("link", { name: "Пригласить в Кабинет" })).toHaveAttribute(
      "href",
      "/crm/clients?partner=7&part=client&panel=open&tab=card",
    );
  });

  it("без права на клиентов подсказки нет", () => {
    show(CHANNELS, meWith("read"));
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("без e-mail у контакта приглашать некуда — только «Добавить e-mail»", () => {
    show({ ...CHANNELS, reasons: { ...CHANNELS.reasons, email: "no_email" } });
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("клиент уже в кабинете — подсказки нет", () => {
    show({ ...CHANNELS, cabinet: true, reasons: { ...CHANNELS.reasons, cabinet: null } });
    expect(screen.queryByRole("link")).toBeNull();
  });
});
