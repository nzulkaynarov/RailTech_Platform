import { cleanup, fireEvent, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { resetLeads } from "../../../mocks/fixtures/leads";
import { resetMessages } from "../../../mocks/fixtures/messages";
import { panelEl, renderAt, setupBotTests, signIn } from "../../../test/botKit";
import { pickCompany } from "../../../test/fields";
import { server } from "../../../test/server";
import type { RequestFormIn } from "../../../shared/api/generated/model";
import {
  type RequestContext,
  emptyRequestForm,
  inviteDefault,
  toRequestPayload,
} from "./formModel";

setupBotTests();

beforeEach(() => {
  resetLeads();
  resetMessages();
});

const WARNING = "У компании открыта заявка на подключение партнёром";
const KEY = "11111111-1111-4111-8111-111111111111";

function open(panel: HTMLElement, title: string): void {
  const head = within(panel).queryByRole("button", {
    name: new RegExp(`^${title}`),
    expanded: false,
  });
  if (head) fireEvent.click(head);
}

async function openWizard(lead: string): Promise<HTMLElement> {
  signIn("manager@demo.example");
  renderAt(`/crm/leads?lead=${lead}&create=1&panel=open&tab=card`);
  const panel = await panelEl();
  await within(panel).findByRole("group", { name: "Кто это?" });
  return panel;
}

async function toClientForm(panel: HTMLElement): Promise<void> {
  fireEvent.click(within(panel).getByRole("radio", { name: "Клиент" }));
  await within(panel).findByRole("form", { name: "Создать заявку" });
}

describe("PARTNER-GUARD: модель формы", () => {
  it("приглашение по умолчанию выключено, когда компания уже на пути партнёра", () => {
    expect(inviteDefault(null)).toBe(true);
    expect(inviteDefault(undefined)).toBe(true);
    for (const hint of ["application", "partner", "supplier"] as const) {
      expect(inviteDefault(hint)).toBe(false);
    }
  });

  it("в теле `invite: false` только у выключенного; по умолчанию поля нет", () => {
    const ctx: RequestContext = {
      lead: null,
      leadChannel: null,
      leadTelegram: null,
      consentGiven: true,
      contacts: [],
    };
    const state = { ...emptyRequestForm(), clientId: 4, fullName: "Демо", email: "a@b.example" };
    expect(toRequestPayload(state, ctx, KEY).invite).toBeUndefined();
    expect(toRequestPayload(state, { ...ctx, invite: true }, KEY).invite).toBeUndefined();
    expect(toRequestPayload(state, { ...ctx, invite: false }, KEY).invite).toBe(false);
  });
});

describe("PARTNER-GUARD: мастер заявки из лида", () => {
  it("у компании лида заявка партнёра: предупреждение, «Партнёр» выбран заранее, «Клиент» остаётся", async () => {
    const panel = await openWizard("L-2095");
    const who = within(panel).getByRole("group", { name: "Кто это?" });
    expect(within(who).getByText(WARNING)).toBeVisible();
    expect(within(who).getByRole("radio", { name: "Партнёр" })).toBeChecked();
    expect(within(panel).getByRole("form", { name: "Партнёр" })).toBeVisible();

    fireEvent.click(within(who).getByRole("radio", { name: "Клиент" }));
    expect(await within(panel).findByRole("form", { name: "Создать заявку" })).toBeVisible();
  });

  it("обычный лид: предупреждения нет, «Клиент» по умолчанию, приглашение включено", async () => {
    const panel = await openWizard("L-2041");
    expect(within(panel).queryByText(WARNING)).toBeNull();
    expect(within(panel).getByRole("radio", { name: "Клиент" })).toBeChecked();
    // у лида только Telegram: приглашению есть куда уйти после отметки сотрудника
    open(panel, "Контакт");
    fireEvent.click(within(panel).getByRole("checkbox", { name: /^Telegram лида/ }));
    open(panel, "Проверка");
    const invite = await within(panel).findByRole("switch", { name: "Пригласить в кабинет" });
    expect(invite).toBeChecked();
    expect(within(panel).getByText(/и кнопку «Открыть кабинет»/)).toBeVisible();
  });

  it("при «Клиент» на проверке приглашение выключено, строка «Клиент получит» без кабинета; сотрудник может включить", async () => {
    const panel = await openWizard("L-2095");
    await toClientForm(panel);
    expect(within(panel).getByText(WARNING)).toBeVisible();
    open(panel, "Проверка");
    const invite = await within(panel).findByRole("switch", { name: "Пригласить в кабинет" });
    expect(invite).not.toBeChecked();
    expect(within(panel).getByText(/Приглашения в кабинет не будет\./)).toBeVisible();
    expect(within(panel).getByText(/Заявка № … принята, считаем/)).toBeVisible();

    fireEvent.click(invite);
    expect(invite).toBeChecked();
    expect(within(panel).getByText(/и кнопку «Открыть кабинет»/)).toBeVisible();
  });

  it("выбрана компания с заявкой партнёра: предупреждение и выключенное приглашение — без лида", async () => {
    signIn("manager@demo.example");
    renderAt("/crm/clients?create=1&panel=open");
    const panel = await panelEl();
    await within(panel).findByRole("form", { name: "Создать заявку" });
    expect(within(panel).queryByText(WARNING)).toBeNull();
    await pickCompany(
      within(panel).getByLabelText("Название компании"),
      "Candidate",
      "Candidate Pump Demo Co",
    );
    expect(await within(panel).findByText(WARNING)).toBeVisible();
    cleanup();
  });

  it("выключенное приглашение уходит на сервер: `invite: false`", async () => {
    let sent: RequestFormIn | null = null;
    server.use(
      http.post("*/api/v1/crm/requests", async ({ request }) => {
        sent = (await request.json()) as RequestFormIn;
        return HttpResponse.json(
          { client_id: 9, deal: 1, lead: "L-2095", created: true, transfer: "pending" },
          { status: 201 },
        );
      }),
    );
    const panel = await openWizard("L-2095");
    await toClientForm(panel);
    await pickCompany(
      within(panel).getByLabelText("Название компании"),
      "Candidate",
      "Candidate Pump Demo Co",
    );
    open(panel, "Запрос");
    fireEvent.change(within(panel).getByLabelText("Письмо или файл запроса"), {
      target: { files: [new File(["%PDF-1.4"], "pismo.pdf", { type: "application/pdf" })] },
    });
    expect(await within(panel).findByText("Загружено: pismo.pdf")).toBeVisible();
    open(panel, "Проверка");
    fireEvent.click(await within(panel).findByRole("button", { name: /Создать заявку/ }));
    await waitFor(() => {
      expect(sent).not.toBeNull();
    });
    expect((sent as RequestFormIn | null)?.invite).toBe(false);
  });
});
