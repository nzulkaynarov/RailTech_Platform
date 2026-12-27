import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AuthContext } from "../../../app/auth/useAuth";
import { buildMe, readSession } from "../../../mocks/mockSession";
import type { LeadCard } from "../../../shared/api/generated/model";
import { setupBotTests, signIn } from "../../../test/botKit";
import { renderUi } from "../../../test/renderUi";
import { LeadAbout } from "./LeadAbout";

setupBotTests();

function card(over: Partial<LeadCard> = {}): LeadCard {
  return {
    lead: "L-2081",
    name: "Дильбар Почтова",
    status: "dialog",
    channel: "email",
    language: "ru",
    assigned: null,
    contacts: { telegram: null, phone: null, email: "dilbar@example.org", company: null },
    reply_via: "email",
    reply_blocked: null,
    consent: { given_at: null, method: null },
    facts: {
      interest: [],
      timeline: null,
      decision_role: null,
      budget_hint: null,
      company: null,
      company_size: null,
      region: null,
    },
    need: null,
    interest: [],
    handoff: null,
    last_messages: [],
    client: null,
    client_contact: null,
    confirmation: null,
    first_response: { due_at: null, overdue: false },
    invitation: null,
    ...over,
  };
}

function show(value: LeadCard): void {
  signIn("manager@demo.example");
  const session = readSession();
  const me = session ? buildMe(session) : null;
  if (!me) throw new Error("нет профиля мока");
  renderUi(
    <AuthContext.Provider value={{ me, mustChangePassword: false }}>
      <LeadAbout card={value} />
    </AuthContext.Provider>,
  );
}

describe("«О лиде»: основание обработки = решение CRM (reply_via)", () => {
  it("ответ уйдёт письмом — «не нужно», а не «писать клиенту нельзя»", async () => {
    show(card());
    expect(
      await screen.findByText("не нужно — клиент написал сам, ответ уйдёт письмом"),
    ).toBeVisible();
    expect(screen.queryByText(/писать клиенту нельзя/)).toBeNull();
  });

  it("ответ уйдёт в кабинет — «не нужно»", async () => {
    show(card({ reply_via: "cabinet" }));
    expect(await screen.findByText("не нужно — ответ уйдёт в кабинет")).toBeVisible();
  });

  it("основание записано — дата, независимо от канала", async () => {
    show(card({ consent: { given_at: "2026-12-01T10:00:00Z", method: null } }));
    expect(await screen.findByText(/дано в боте/)).toBeVisible();
  });
});

describe("лид из письма в «О лиде»", () => {
  it("запрос — тема и «Открыть письмо» со ссылкой на письмо, не текст", async () => {
    show(
      card({
        need: "Нужен прайс на задвижки",
        letter: { id: 18, subject: "Нужен прайс на задвижки" },
      }),
    );
    expect(await screen.findByText(/Нужен прайс на задвижки/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Открыть письмо" })).toHaveAttribute(
      "href",
      "/eds/mail/18",
    );
  });
});

describe("«О лиде»: названная, но не подтверждённая компания", () => {
  it("строка «Компания» говорит, что лид называет себя контактом и это не подтверждено", async () => {
    show(card({ unconfirmed_company: "ООО Демо" }));
    expect(
      await screen.findByText("Называет себя контактом компании ООО Демо — не подтверждено"),
    ).toBeVisible();
  });
});
