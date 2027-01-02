import { fireEvent, waitFor, within, screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import type { AiModel } from "../../../shared/api/generated/model";
import { server } from "../../../test/server";
import { openCard, renderAt, panelEl, setupIntegrationsTests, signIn } from "./testkit";

setupIntegrationsTests();

const PASSWORD = "demo-pass-1";
const NEW_KEY = "demo-provider-key-77qq";

function role(alias: string, provider: "anthropic" | "gemini", extra: Partial<AiModel> = {}) {
  return {
    alias,
    provider,
    model: `${provider}/demo-model`,
    health: "ok",
    health_detail: null,
    checked_at: "2026-10-26T08:00:00Z",
    check_stale: false,
    api_base: null,
    provider_problem: null,
    today_usd: 0,
    key_source: "env",
    key_last4: null,
    ...extra,
  } satisfies AiModel;
}

const ROLES = [
  role("dialog-model", "anthropic", { health: "problem", provider_problem: "key_rejected" }),
  role("qualifier-model", "anthropic", { health: "problem", provider_problem: "key_rejected" }),
  role("judge-model", "anthropic", { health: "problem", provider_problem: "key_rejected" }),
  role("fallback-model", "gemini", { health: "unknown", check_stale: true }),
  role("embed-model", "gemini", { key_source: null }),
];

/** Два провайдера, пять ролей; смены ключа записываются, ответ задаёт тест. */
function serve(answer: () => Response) {
  const sent: { provider: string; body: unknown }[] = [];
  server.use(
    http.get("*/admin/integrations/models", () => HttpResponse.json({ items: ROLES })),
    http.put("*/admin/integrations/models/providers/:provider/key", async ({ request, params }) => {
      sent.push({ provider: String(params["provider"]), body: await request.json() });
      return answer();
    }),
  );
  return sent;
}

async function panel(): Promise<HTMLElement> {
  signIn("admin@demo.example");
  return openCard("models");
}

async function providerRows(side: HTMLElement): Promise<HTMLElement[]> {
  const list = await within(side).findByRole("list", { name: "Ключи провайдеров" });
  return within(list).getAllByRole("listitem");
}

function submit(form: HTMLElement) {
  fireEvent.change(within(form).getByLabelText("Новый ключ"), { target: { value: NEW_KEY } });
  fireEvent.change(within(form).getByLabelText("Ваш пароль администратора"), {
    target: { value: PASSWORD },
  });
  fireEvent.click(within(form).getByRole("button", { name: "Применить ключ" }));
}

describe("«Модели ИИ»: один ключ — одно место", () => {
  it("строка на провайдера: откуда ключ, его роли, состояние от CRM и одна кнопка", async () => {
    serve(() => HttpResponse.json({}));
    const side = await panel();
    const rows = await providerRows(side);
    expect(rows).toHaveLength(2);
    const [anthropic, gemini] = rows as [HTMLElement, HTMLElement];
    expect(
      within(anthropic).getByText("Роли: Диалог с клиентом, Квалификатор лида, Проверка качества"),
    ).toBeVisible();
    expect(within(gemini).getByText("Роли: Запасная модель, Поиск по базе знаний")).toBeVisible();
    expect(within(anthropic).getByText("Ключ отклонён")).toBeVisible();
    expect(within(gemini).getByText("Работает")).toBeVisible();
    expect(within(anthropic).getByText(/из настроек сервера/)).toBeVisible();
    // «не менялся из Платформы» — тот же ключ сервера, а не «разные ключи»
    expect(within(gemini).getByText(/из настроек сервера/)).toBeVisible();
    // кнопка есть и у исправного провайдера — плановая смена ключа
    for (const row of rows) {
      expect(within(row).getAllByRole("button")).toHaveLength(1);
      expect(within(row).getByRole("button")).toHaveAccessibleName(/^Сменить ключ: /);
    }
    // ни одна роль провайдера с отклонённым ключом не «Работает»; старая проверка — не «Работает»
    const roles = within(side).getByRole("list", { name: "Модели ИИ" });
    const row = (name: string) => within(roles).getByText(name).closest("li") as HTMLElement;
    expect(within(row("Квалификатор лида")).queryByText("Работает")).not.toBeInTheDocument();
    expect(
      within(row("Квалификатор лида")).getByText(/нажмите «Сменить ключ» у провайдера вверху/),
    ).toBeVisible();
    expect(within(row("Запасная модель")).getByText("Давно не проверялась")).toBeVisible();
    expect(within(row("Запасная модель")).getByText(/^Проверено: 26\.10\.2026/)).toBeVisible();
  });

  it("«Сменить ключ»: один ключ и один пароль — ОДИН запрос на провайдера, роли названы", async () => {
    const sent = serve(() =>
      HttpResponse.json({
        provider: "anthropic",
        checked: true,
        roles: ["dialog-model", "judge-model", "qualifier-model"].map((alias) => ({
          alias,
          provider: "anthropic",
          model: "demo-model",
          key_source: "crm",
          reindex_required: false,
          quality_check_recommended: false,
        })),
      }),
    );
    const side = await panel();
    const [anthropic] = (await providerRows(side)) as [HTMLElement];
    fireEvent.click(within(anthropic).getByRole("button"));
    const form = await within(anthropic).findByRole("form", {
      name: "Новый ключ Anthropic (Claude)",
    });
    submit(form);

    expect(
      await within(anthropic).findByText(
        /Ключ принят для ролей: Диалог с клиентом, Проверка качества, Квалификатор лида/,
      ),
    ).toBeVisible();
    expect(sent).toEqual([
      { provider: "anthropic", body: { api_key: NEW_KEY, password: PASSWORD } },
    ]);
    expect(document.body.textContent).not.toContain(NEW_KEY);
  });

  it("отказ: причина на месте, ничего не изменилось", async () => {
    const sent = serve(() =>
      HttpResponse.json(
        {
          code: "INTEGRATION_FAILED",
          message: "x",
          source: "crm",
          details: { reason: "litellm_unavailable" },
        },
        { status: 502 },
      ),
    );
    const side = await panel();
    const [anthropic] = (await providerRows(side)) as [HTMLElement];
    fireEvent.click(within(anthropic).getByRole("button"));
    const form = await within(anthropic).findByRole("form", { name: /Новый ключ/ });
    submit(form);

    expect(await within(form).findByRole("alert")).toHaveTextContent(/Шлюз моделей не отвечает/);
    expect(within(anthropic).queryByText(/Ключ принят/)).not.toBeInTheDocument();
    expect(within(anthropic).getByText("Ключ отклонён")).toBeVisible();
    expect(sent).toHaveLength(1);
  });

  it("ссылка `?key=<провайдер>` открывает форму ключа сразу", async () => {
    serve(() => HttpResponse.json({}));
    signIn("admin@demo.example");
    renderAt("/admin/integrations?card=models&panel=open&key=gemini");
    const side = await panelEl();
    expect(
      await within(side).findByRole("form", { name: "Новый ключ Google Gemini" }),
    ).toBeVisible();
  });

  it("смена модели роли без ключа: ключ провайдера остаётся; свой ключ — только явно", async () => {
    signIn("admin@demo.example");
    const side = await openCard("models");
    const roles = await within(side).findByRole("list", { name: "Модели ИИ" });
    const dialog = within(roles).getByText("Диалог с клиентом").closest("li") as HTMLElement;
    fireEvent.click(within(dialog).getByRole("button", { name: /Сменить модель/ }));
    const form = within(dialog).getByRole("form", { name: "Сменить модель: Диалог с клиентом" });
    expect(within(form).queryByLabelText("Отдельный ключ роли")).not.toBeInTheDocument();
    expect(within(form).getByText(/Ключ провайдера меняется выше/)).toBeVisible();
    fireEvent.change(within(form).getByLabelText("Модель"), {
      target: { value: "claude-demo-chat-2" },
    });
    fireEvent.change(within(form).getByLabelText("Ваш пароль администратора"), {
      target: { value: PASSWORD },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Сменить модель" }));

    expect(
      await within(dialog).findByText("Ключ задан в Платформе и хранится зашифрованным."),
    ).toBeVisible();
    await waitFor(() => {
      expect(within(dialog).getByText(/claude-demo-chat-2/, { selector: "p" })).toBeVisible();
    });
    expect(within(dialog).getByText("•••• 77aa")).toBeVisible();
  });

  async function roleForm() {
    signIn("admin@demo.example");
    const side = await openCard("models");
    const roles = await within(side).findByRole("list", { name: "Модели ИИ" });
    const dialog = within(roles).getByText("Диалог с клиентом").closest("li") as HTMLElement;
    fireEvent.click(within(dialog).getByRole("button", { name: /Сменить модель/ }));
    return within(dialog).getByRole("form", { name: "Сменить модель: Диалог с клиентом" });
  }

  it("форма роли до нажатия говорит, что будет с ключом: тот же провайдер — не изменится", async () => {
    const form = await roleForm();
    expect(within(form).getByText("Ключ роли не изменится.")).toBeVisible();
  });

  it("другой адрес API — без ключа кнопка недоступна, и сказано почему", async () => {
    const form = await roleForm();
    fireEvent.change(within(form).getByLabelText("Адрес API (необязательно)"), {
      target: { value: "https://gateway.example.invalid/v1" },
    });
    expect(within(form).getByText(/^Адрес API изменён — введите ключ/)).toBeVisible();
    expect(within(form).queryByText("Ключ роли не изменится.")).not.toBeInTheDocument();
    fireEvent.change(within(form).getByLabelText("Ваш пароль администратора"), {
      target: { value: PASSWORD },
    });
    expect(within(form).getByRole("button", { name: "Сменить модель" })).toBeDisabled();
    expect(within(form).getByLabelText("Ключ Anthropic (Claude)")).toBeVisible();
  });

  it("другой провайдер — сказано, что нужен его ключ, поле открыто", async () => {
    const form = await roleForm();
    fireEvent.mouseDown(within(form).getByRole("combobox", { name: "Провайдер" }));
    fireEvent.click(await screen.findByTitle("Google Gemini"));
    expect(within(form).getByText(/^Провайдер другой — введите ключ Google Gemini/)).toBeVisible();
    fireEvent.change(within(form).getByLabelText("Ваш пароль администратора"), {
      target: { value: PASSWORD },
    });
    expect(within(form).getByRole("button", { name: "Сменить модель" })).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Ключ Google Gemini"), {
      target: { value: "demo-provider-key-91zx" },
    });
    expect(within(form).getByRole("button", { name: "Сменить модель" })).toBeEnabled();
  });
});

describe("«Внешние сервисы»: отклонённый ключ ведёт к форме ключа", () => {
  it("кнопка у строки провайдера открывает «Модели ИИ» с формой этого провайдера", async () => {
    signIn("admin@demo.example");
    const side = await openCard("services");
    const link = await within(side).findByRole("link", { name: "Сменить ключ: OpenAI" });
    fireEvent.click(link);
    expect(
      await within(await panelEl()).findByRole("form", { name: "Новый ключ OpenAI" }),
    ).toBeVisible();
  });
});
