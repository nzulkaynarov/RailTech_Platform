import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, delay, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../app/shell/panelsStore";
import { readEmployees, writeEmployees } from "../../mocks/fixtures/employees";
import { endSession } from "../../mocks/mockSession";
import {
  getGetEmployeeQueryKey,
  getGetWebLeadSignalStateQueryKey,
} from "../../shared/api/generated/platform-bff";
import i18n from "../../shared/i18n";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";
import { setViewportWidth } from "../../test/viewport";

type Telegram = "linked" | "not_linked" | "blocked";
type Reason = "not_started" | "blocked" | "other" | undefined;

/** Состояние Telegram демо-сотрудников задаёт тест: остальные поля — как в фикстуре */
function setStates(states: Record<string, [Telegram, Reason?]>) {
  writeEmployees(
    readEmployees().map((e) => {
      const state = states[e.id];
      if (!state) return e;
      const rest: Partial<typeof e> = { ...e };
      delete rest.telegram_reason;
      return {
        ...(rest as typeof e),
        telegram: state[0],
        telegram_linked: state[0] !== "not_linked",
        ...(state[1] ? { telegram_reason: state[1] } : {}),
      };
    }),
  );
}

const MANAGER = "u-demo-manager";
const SUPPLY = "u-demo-supply";
const ACCOUNTANT = "u-demo-accountant";

beforeEach(() => {
  window.localStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  cleanup();
  endSession();
});

async function list(path = "/admin/org?view=list") {
  signInAs("admin@demo.example");
  const app = renderApp(path);
  await screen.findByRole("row", { name: /Демо Менеджеров/ });
  return app;
}
const row = (name: RegExp) => screen.getByRole("row", { name });

describe("Колонка «Telegram» списка сотрудников", () => {
  it("три состояния словами; «Проверить ещё раз» только у «Не доходит»", async () => {
    setStates({ [MANAGER]: ["linked"], [SUPPLY]: ["not_linked"], [ACCOUNTANT]: ["blocked"] });
    await list();
    expect(screen.getByRole("columnheader", { name: "Telegram" })).toBeVisible();
    const linked = row(/Демо Менеджеров/);
    expect(within(linked).getByText("Привязан")).toBeVisible();
    expect(within(linked).queryByRole("button", { name: "Проверить ещё раз" })).toBeNull();
    const none = row(/Демо Снабженцев/);
    expect(within(none).getByText("Не привязан")).toBeVisible();
    expect(within(none).queryByRole("button", { name: "Проверить ещё раз" })).toBeNull();
    const failing = row(/Демо Бухгалтеров/);
    expect(within(failing).getByText("Не доходит")).toBeVisible();
    expect(within(failing).getByRole("button", { name: "Проверить ещё раз" })).toBeVisible();
  });

  it.each([
    ["not_started", "бот не запущен у сотрудника"],
    ["blocked", "сотрудник остановил бота"],
  ] as const)("причина %s — «%s»", async (reason, words) => {
    setStates({ [ACCOUNTANT]: ["blocked", reason] });
    await list();
    expect(within(row(/Демо Бухгалтеров/)).getByText(words)).toBeVisible();
  });

  it("причина «другая» или без причины — только «Не доходит»", async () => {
    setStates({ [ACCOUNTANT]: ["blocked", "other"], [SUPPLY]: ["blocked"] });
    await list();
    for (const name of [/Демо Бухгалтеров/, /Демо Снабженцев/]) {
      const failing = row(name);
      expect(within(failing).getByText("Не доходит")).toBeVisible();
      expect(failing.querySelector(".pf-tgs-reason")).toBeNull();
    }
  });

  it("на узком экране состояние и действие есть в строке списка", async () => {
    setViewportWidth(390);
    setStates({ [ACCOUNTANT]: ["blocked", "blocked"] });
    signInAs("admin@demo.example");
    renderApp("/admin/org?view=list");
    const item = (await screen.findByText("Демо Бухгалтеров")).closest("li");
    expect(item).not.toBeNull();
    const inRow = within(item as HTMLElement);
    expect(inRow.getByText("Не доходит")).toBeVisible();
    expect(inRow.getByText("сотрудник остановил бота")).toBeVisible();
    expect(inRow.getByRole("button", { name: "Проверить ещё раз" })).toBeVisible();
  });
});

describe("Отбор «Telegram не доходит · N»", () => {
  it("чип с числом включает и снимает отбор", async () => {
    setStates({
      [MANAGER]: ["linked"],
      [SUPPLY]: ["blocked", "not_started"],
      [ACCOUNTANT]: ["blocked", "blocked"],
    });
    await list();
    const chip = screen.getByRole("button", { name: "Telegram не доходит · 2" });
    expect(chip).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(chip);
    await waitFor(() => {
      expect(screen.queryByRole("row", { name: /Демо Менеджеров/ })).toBeNull();
    });
    expect(row(/Демо Бухгалтеров/)).toBeVisible();
    expect(row(/Демо Снабженцев/)).toBeVisible();
    expect(chip).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(chip);
    expect(await screen.findByRole("row", { name: /Демо Менеджеров/ })).toBeVisible();
  });

  it("ссылка с «Главной» открывает список с включённым отбором", async () => {
    setStates({ [ACCOUNTANT]: ["blocked", "other"] });
    signInAs("admin@demo.example");
    renderApp("/admin/org?view=list&telegram=failing");
    await screen.findByRole("row", { name: /Демо Бухгалтеров/ });
    expect(screen.queryByRole("row", { name: /Демо Менеджеров/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Telegram не доходит · 1" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("когда таких нет — чипа нет", async () => {
    setStates({ [ACCOUNTANT]: ["linked"] });
    await list();
    expect(screen.queryByRole("button", { name: /Telegram не доходит/ })).toBeNull();
  });

  it("открыт ?telegram=failing, а таких нет — отбор убирается из адреса, список полный", async () => {
    setStates({ [ACCOUNTANT]: ["linked"] });
    signInAs("admin@demo.example");
    const { router } = renderApp("/admin/org?view=list&telegram=failing");
    expect(await screen.findByRole("row", { name: /Демо Менеджеров/ })).toBeVisible();
    await waitFor(() => {
      expect(router.state.location.search).not.toContain("telegram");
    });
    expect(row(/Демо Бухгалтеров/)).toBeVisible();
  });

  it("проверенный остаётся в отборе с итогом; число в чипе уменьшается; снятие отбора убирает его", async () => {
    setStates({ [ACCOUNTANT]: ["blocked", "other"], [SUPPLY]: ["blocked", "not_started"] });
    signInAs("admin@demo.example");
    renderApp("/admin/org?view=list&telegram=failing");
    await screen.findByRole("row", { name: /Демо Бухгалтеров/ });
    expect(screen.getByRole("button", { name: "Telegram не доходит · 2" })).toBeVisible();
    server.use(
      http.post("*/admin/users/:id/telegram-check", () => {
        setStates({ [ACCOUNTANT]: ["linked"] });
        return HttpResponse.json({ delivered: true, checked_at: "2026-12-11T05:42:00Z" });
      }),
    );
    fireEvent.click(
      within(row(/Демо Бухгалтеров/)).getByRole("button", { name: "Проверить ещё раз" }),
    );
    const inRow = within(row(/Демо Бухгалтеров/));
    expect(await inRow.findByText("Сообщение доставлено в 10:42")).toBeVisible();
    expect(await screen.findByRole("button", { name: "Telegram не доходит · 1" })).toBeVisible();
    await waitFor(() => {
      expect(within(row(/Демо Бухгалтеров/)).getByText("Привязан")).toBeVisible();
    });
    expect(within(row(/Демо Бухгалтеров/)).getByText("Сообщение доставлено в 10:42")).toBeVisible();
    expect(row(/Демо Снабженцев/)).toBeVisible();
    expect(screen.queryByRole("row", { name: /Демо Менеджеров/ })).toBeNull();
    // отбор снят и включён заново — проверенный уходит
    const chip = screen.getByRole("button", { name: "Telegram не доходит · 1" });
    fireEvent.click(chip);
    fireEvent.click(await screen.findByRole("button", { name: "Telegram не доходит · 1" }));
    await waitFor(() => {
      expect(screen.queryByRole("row", { name: /Демо Бухгалтеров/ })).toBeNull();
    });
  });

  it("у отключённого сотрудника с «Не доходит» кнопки нет", async () => {
    setStates({ "u-demo-disabled": ["blocked", "blocked"] });
    await list();
    const inRow = within(row(/Демо Отключённый/));
    expect(inRow.getByText("Не доходит")).toBeVisible();
    expect(inRow.queryByRole("button", { name: "Проверить ещё раз" })).toBeNull();
  });
});

describe("«Проверить ещё раз»", () => {
  const press = (name: RegExp) => {
    const button = within(row(name)).getByRole("button", { name: "Проверить ещё раз" });
    fireEvent.click(button);
    return button;
  };
  const answer = (body: Record<string, unknown>) => {
    server.use(
      http.post("*/admin/users/:id/telegram-check", () =>
        HttpResponse.json({ checked_at: "2026-12-11T05:42:00Z", ...body }),
      ),
    );
  };

  it("доставлено — строка «Привязан» без кнопки, под ней «Сообщение доставлено в ЧЧ:ММ»", async () => {
    setStates({ [ACCOUNTANT]: ["blocked", "not_started"] });
    await list();
    server.use(
      http.post("*/admin/users/:id/telegram-check", () => {
        setStates({ [ACCOUNTANT]: ["linked"] }); // CRM снимает метку
        return HttpResponse.json({ delivered: true, checked_at: "2026-12-11T05:42:00Z" });
      }),
    );
    press(/Демо Бухгалтеров/);
    const inRow = within(row(/Демо Бухгалтеров/));
    expect(await inRow.findByText("Сообщение доставлено в 10:42")).toBeVisible();
    await waitFor(() => {
      expect(inRow.getByText("Привязан")).toBeVisible();
    });
    expect(inRow.queryByRole("button", { name: "Проверить ещё раз" })).toBeNull();
    expect(inRow.getByText("Сообщение доставлено в 10:42")).toBeVisible();
  });

  it.each([
    ["not_linked", "Telegram не привязан"],
    ["inactive", "Сотрудник отключён"],
    ["temporary", "Не удалось проверить — повторите позже"],
  ])("причина %s — «%s»", async (reason, words) => {
    setStates({ [ACCOUNTANT]: ["blocked", "not_started"] });
    await list();
    answer({ delivered: false, reason });
    press(/Демо Бухгалтеров/);
    expect(await within(row(/Демо Бухгалтеров/)).findByText(words)).toBeVisible();
  });

  it.each([
    ["not_started", "бот не запущен у сотрудника"],
    ["blocked", "сотрудник остановил бота"],
    ["other", null],
  ] as const)(
    "причина %s та же — «Проверено в ЧЧ:ММ: не доходит», причина на месте",
    async (reason, words) => {
      setStates({ [ACCOUNTANT]: ["blocked", reason] });
      await list();
      answer({ delivered: false, reason });
      press(/Демо Бухгалтеров/);
      const inRow = within(row(/Демо Бухгалтеров/));
      expect(await inRow.findByText("Проверено в 10:42: не доходит")).toBeVisible();
      expect(inRow.getByText("Не доходит")).toBeVisible();
      if (words) expect(inRow.getByText(words)).toBeVisible();
    },
  );

  it("бот не подключён — сообщение и ссылка на настройку Telegram", async () => {
    setStates({ [ACCOUNTANT]: ["blocked", "not_started"] });
    await list();
    answer({ delivered: false, reason: "bot_off" });
    press(/Демо Бухгалтеров/);
    const inRow = within(row(/Демо Бухгалтеров/));
    expect(await inRow.findByText(/Бот не подключён/)).toBeVisible();
    expect(inRow.getByRole("link", { name: "Настроить Telegram" })).toHaveAttribute(
      "href",
      "/admin/telegram",
    );
  });

  it.each([
    ["not_started", "бот не запущен у сотрудника"],
    ["blocked", "сотрудник остановил бота"],
    ["other", null],
  ] as const)("отказ %s — строка «Не доходит» с обновлённой причиной", async (reason, words) => {
    setStates({ [ACCOUNTANT]: ["blocked", reason === "blocked" ? "other" : "blocked"] });
    await list();
    // CRM обновляет метку, список перечитывается и показывает новую причину
    server.use(
      http.post("*/admin/users/:id/telegram-check", () => {
        setStates({ [ACCOUNTANT]: ["blocked", reason] });
        return HttpResponse.json({
          delivered: false,
          reason,
          checked_at: "2026-12-11T05:42:00Z",
        });
      }),
    );
    press(/Демо Бухгалтеров/);
    const inRow = within(row(/Демо Бухгалтеров/));
    if (words) expect(await inRow.findByText(words)).toBeVisible();
    else
      await waitFor(() => {
        expect(row(/Демо Бухгалтеров/).querySelector(".pf-tgs-reason")).toBeNull();
      });
    expect(inRow.getByText("Не доходит")).toBeVisible();
  });

  it.each([
    [
      "сбой сервера",
      () => HttpResponse.json({ code: "INTERNAL_ERROR", message: "x" }, { status: 500 }),
    ],
    ["обрыв сети", () => HttpResponse.error()],
  ])("%s — понятное сообщение, кнопка снова доступна", async (_name, response) => {
    setStates({ [ACCOUNTANT]: ["blocked", "not_started"] });
    await list();
    server.use(http.post("*/admin/users/:id/telegram-check", response));
    const button = press(/Демо Бухгалтеров/);
    expect(
      await within(row(/Демо Бухгалтеров/)).findByText("Не удалось проверить — повторите позже"),
    ).toBeVisible();
    await waitFor(() => {
      expect(button).toBeEnabled();
      expect(button).not.toHaveClass("ant-btn-loading");
    });
  });

  it("пока идёт проверка — кнопка в загрузке, второе нажатие запроса не шлёт", async () => {
    setStates({ [ACCOUNTANT]: ["blocked", "not_started"] });
    await list();
    let calls = 0;
    server.use(
      http.post("*/admin/users/:id/telegram-check", async () => {
        calls += 1;
        await delay(300);
        return HttpResponse.json({ delivered: true, checked_at: "2026-12-11T05:42:00Z" });
      }),
    );
    const button = press(/Демо Бухгалтеров/);
    await waitFor(() => {
      expect(button).toHaveClass("ant-btn-loading");
    });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(await within(row(/Демо Бухгалтеров/)).findByText(/Сообщение доставлено/)).toBeVisible();
    expect(calls).toBe(1);
  });

  it("после ответа перечитываются список, карточка и состояние сигнала", async () => {
    setStates({ [ACCOUNTANT]: ["blocked", "not_started"] });
    const { queryClient } = await list();
    let reads = 0;
    server.use(
      http.get("*/admin/users", () => {
        reads += 1;
        return HttpResponse.json({ items: [] });
      }),
    );
    queryClient.setQueryData(getGetWebLeadSignalStateQueryKey(), {
      web_lead_reaches_nobody: false,
      recipients: 1,
      in_telegram: 1,
    });
    queryClient.setQueryData(getGetEmployeeQueryKey(ACCOUNTANT), { id: ACCOUNTANT });
    expect(queryClient.getQueryState(getGetEmployeeQueryKey(ACCOUNTANT))?.isInvalidated).toBe(
      false,
    );
    answer({ delivered: true });
    press(/Демо Бухгалтеров/);
    await waitFor(() => {
      expect(reads).toBeGreaterThan(0);
    });
    expect(queryClient.getQueryState(getGetWebLeadSignalStateQueryKey())?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(getGetEmployeeQueryKey(ACCOUNTANT))?.isInvalidated).toBe(true);
  });
});

describe("Карточка сотрудника", () => {
  async function card(id: string) {
    signInAs("admin@demo.example");
    renderApp(`/admin/org/${id}`);
    return within(await screen.findByTestId("cap-page"));
  }

  it("«Сведения»: то же состояние с причиной и «Проверить ещё раз»", async () => {
    setStates({ [ACCOUNTANT]: ["blocked", "blocked"] });
    const page = await card(ACCOUNTANT);
    expect(await page.findByText("Не доходит")).toBeVisible();
    expect(page.getByText("сотрудник остановил бота")).toBeVisible();
    server.use(
      http.post("*/admin/users/:id/telegram-check", () =>
        HttpResponse.json({ delivered: true, checked_at: "2026-12-11T05:42:00Z" }),
      ),
    );
    fireEvent.click(page.getByRole("button", { name: "Проверить ещё раз" }));
    expect(await page.findByText("Сообщение доставлено в 10:42")).toBeVisible();
  });

  it("у «Привязан» кнопки нет", async () => {
    setStates({ [MANAGER]: ["linked"] });
    const page = await card(MANAGER);
    expect(await page.findByText("Привязан")).toBeVisible();
    expect(page.queryByRole("button", { name: "Проверить ещё раз" })).toBeNull();
  });

  it("у «Не привязан» проверять нечего", async () => {
    setStates({ [SUPPLY]: ["not_linked"] });
    const page = await card(SUPPLY);
    expect(await page.findByText("Не привязан")).toBeVisible();
    expect(page.queryByRole("button", { name: "Проверить ещё раз" })).toBeNull();
  });
});
