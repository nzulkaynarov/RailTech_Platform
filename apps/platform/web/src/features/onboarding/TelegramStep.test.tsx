import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, delay, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../app/shell/panelsStore";
import { endSession } from "../../mocks/mockSession";
import { TELEGRAM_CONFIRM_KEY } from "../../mocks/profileStore";
import i18n from "../../shared/i18n";
import { resetTelegramStep } from "./telegramStepFlag";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";
import { setViewportWidth } from "../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  cleanup();
  endSession();
});

function firstLogin(email: string) {
  window.localStorage.setItem("rt-pf-mock-onboarding", "pending");
  signInAs(email);
  renderApp("/dashboard/queue");
}

const TITLE = "Привяжите Telegram";

describe("Шаг «Привяжите Telegram» первого входа", () => {
  it("непривязанному показывается ссылка на бота, ожидание и «Пропустить» с подсказкой", async () => {
    firstLogin("supply@demo.example"); // Telegram не привязан
    expect(await screen.findByRole("heading", { name: TITLE })).toBeInTheDocument();
    const open = await screen.findByRole("link", { name: "Открыть бота" });
    expect(open).toHaveAttribute("href", expect.stringContaining("https://t.me/"));
    expect(screen.getByText("Ждём, когда вы нажмёте «Запустить» в боте")).toBeInTheDocument();
    expect(screen.getByText("Привязать позже: Профиль → Telegram")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: /Добро пожаловать/ })).toBeNull();
  });

  it("привязанному шаг не показывается", async () => {
    firstLogin("manager@demo.example"); // Telegram привязан
    expect(await screen.findByRole("dialog", { name: /Добро пожаловать/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: TITLE })).toBeNull();
  });

  it("сотруднику, уже прошедшему первый вход, шаг не показывается", async () => {
    signInAs("supply@demo.example");
    renderApp("/dashboard/queue");
    await screen.findByRole("button", { name: "Помощь (клавиша ?)" });
    expect(screen.queryByRole("heading", { name: TITLE })).toBeNull();
  });

  it("«Пропустить» закрывает шаг и запоминается: дальше приветствие, повторно шаг не открывается", async () => {
    firstLogin("supply@demo.example");
    fireEvent.click(await screen.findByRole("button", { name: "Пропустить" }));
    expect(await screen.findByRole("dialog", { name: /Добро пожаловать/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: TITLE })).toBeNull();
    cleanup();
    renderApp("/dashboard/queue"); // тот же сеанс
    await screen.findByRole("button", { name: "Помощь (клавиша ?)" });
    expect(screen.queryByRole("heading", { name: TITLE })).toBeNull();
  });

  it("после привязки: «сообщение доставлено в ЧЧ:ММ» и «Продолжить»; сам шаг не закрывается", async () => {
    firstLogin("supply@demo.example");
    await screen.findByRole("link", { name: "Открыть бота" });
    window.localStorage.setItem(`${TELEGRAM_CONFIRM_KEY}-u-demo-supply`, "supply_demo");
    const status = await screen.findByText(
      /Связь проверена: сообщение доставлено в \d{2}:\d{2}/,
      undefined,
      { timeout: 6000 },
    );
    expect(status).toBeInTheDocument();
    const next = screen.getByRole("button", { name: "Продолжить" });
    expect(screen.getByRole("heading", { name: TITLE })).toBeInTheDocument();
    fireEvent.click(next);
    expect(await screen.findByRole("dialog", { name: /Добро пожаловать/ })).toBeInTheDocument();
  }, 15_000);

  it("CRM не подтвердила доставку: «Telegram привязан», факта доставки нет", async () => {
    server.use(
      http.post("*/me/test-notification", () =>
        HttpResponse.json(
          { code: "CONFLICT", message: "x", details: { reason: "telegram_refused" } },
          { status: 409 },
        ),
      ),
    );
    firstLogin("supply@demo.example");
    await screen.findByRole("link", { name: "Открыть бота" });
    window.localStorage.setItem(`${TELEGRAM_CONFIRM_KEY}-u-demo-supply`, "supply_demo");
    expect(
      await screen.findByText("Telegram привязан", undefined, { timeout: 6000 }),
    ).toBeVisible();
    expect(screen.queryByText(/сообщение доставлено/)).toBeNull();
    expect(screen.getByRole("button", { name: "Продолжить" })).toBeEnabled();
  }, 15_000);
});

describe("Шаг «Привяжите Telegram»: сбои не запирают человека", () => {
  const linkFails: [string, () => Response][] = [
    ["4xx", () => HttpResponse.json({ code: "FORBIDDEN", message: "x" }, { status: 403 })],
    [
      "5xx",
      () => HttpResponse.json({ code: "BACKEND_UNAVAILABLE", message: "x" }, { status: 503 }),
    ],
    ["сеть", () => HttpResponse.error()],
  ];
  for (const [name, answer] of linkFails) {
    it(`билет не выпущен (${name}): есть повтор и «Пропустить», он ведёт дальше`, async () => {
      server.use(http.post("*/me/telegram-link", answer));
      firstLogin("supply@demo.example");
      expect(await screen.findByRole("heading", { name: TITLE })).toBeInTheDocument();
      expect(await screen.findByRole("alert")).toHaveTextContent(/\S/);
      expect(screen.getByRole("button", { name: "Получить новую ссылку" })).toBeEnabled();
      fireEvent.click(screen.getByRole("button", { name: "Пропустить" }));
      expect(await screen.findByRole("dialog", { name: /Добро пожаловать/ })).toBeInTheDocument();
    });
  }

  it("профиль не открылся: шага нет, приложение открыто", async () => {
    server.use(
      http.get("*/me/profile", () =>
        HttpResponse.json({ code: "BACKEND_UNAVAILABLE", message: "x" }, { status: 503 }),
      ),
    );
    firstLogin("supply@demo.example");
    expect(await screen.findByRole("dialog", { name: /Добро пожаловать/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: TITLE })).toBeNull();
  });

  it("бот не подключён (NOT_CONFIGURED): шаг не показывается, приложение открывается сразу", async () => {
    server.use(
      http.post("*/me/telegram-link", () =>
        HttpResponse.json({ code: "NOT_CONFIGURED", message: "x", source: "crm" }, { status: 409 }),
      ),
    );
    firstLogin("supply@demo.example");
    expect(await screen.findByRole("dialog", { name: /Добро пожаловать/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: TITLE })).toBeNull();
  });

  it("привязали в другом месте, билета нет: проверка уходит один раз, «Продолжить» доступна", async () => {
    let calls = 0;
    let linked = false;
    server.use(
      http.post("*/me/telegram-link", () =>
        HttpResponse.json({ code: "BACKEND_UNAVAILABLE", message: "x" }, { status: 503 }),
      ),
      http.get("*/me/profile", () =>
        HttpResponse.json({
          name: "Демо",
          email: "supply@demo.example",
          language: "ru",
          timezone: "Asia/Tashkent",
          telegram: { linked },
          covering: [],
        }),
      ),
      http.post("*/me/test-notification", () => {
        calls += 1;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    firstLogin("supply@demo.example");
    await screen.findByRole("button", { name: "Получить новую ссылку" });
    linked = true;
    await new Promise((resolve) => setTimeout(resolve, 5200)); // профиль «устарел» (staleTime 5 с)
    window.dispatchEvent(new Event("visibilitychange")); // вернулись на вкладку — профиль перезапрашивается
    expect(
      await screen.findByText(/Связь проверена: сообщение доставлено в \d{2}:\d{2}/),
    ).toBeVisible();
    expect(calls).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "Продолжить" }));
    expect(await screen.findByRole("dialog", { name: /Добро пожаловать/ })).toBeInTheDocument();
  }, 20_000);

  it("проверочное сообщение уходит ровно один раз", async () => {
    let calls = 0;
    server.use(
      http.post("*/me/test-notification", () => {
        calls += 1;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    firstLogin("supply@demo.example");
    await screen.findByRole("link", { name: "Открыть бота" });
    window.localStorage.setItem(`${TELEGRAM_CONFIRM_KEY}-u-demo-supply`, "supply_demo");
    await screen.findByText(/Связь проверена/, undefined, { timeout: 6000 });
    await new Promise((resolve) => setTimeout(resolve, 3500));
    expect(calls).toBe(1);
  }, 15_000);

  it("CRM не отвечает на проверочное сообщение: через 10 с «Telegram привязан», «Продолжить» доступна", async () => {
    server.use(
      http.post("*/me/test-notification", async () => {
        await delay("infinite");
        return new HttpResponse(null, { status: 204 });
      }),
    );
    firstLogin("supply@demo.example");
    await screen.findByRole("link", { name: "Открыть бота" });
    window.localStorage.setItem(`${TELEGRAM_CONFIRM_KEY}-u-demo-supply`, "supply_demo");
    expect(await screen.findByText("Проверяем связь…", undefined, { timeout: 6000 })).toBeVisible();
    expect(screen.getByRole("button", { name: "Продолжить" })).toBeEnabled();
    expect(
      await screen.findByText("Telegram привязан", undefined, { timeout: 12_000 }),
    ).toBeVisible();
    expect(screen.queryByText(/доставлено/)).toBeNull();
  }, 30_000);

  it("флаг прежнего человека в этом сеансе не скрывает шаг новому", async () => {
    firstLogin("supply@demo.example");
    fireEvent.click(await screen.findByRole("button", { name: "Пропустить" }));
    await screen.findByRole("dialog", { name: /Добро пожаловать/ });
    cleanup();
    endSession();
    resetTelegramStep(); // выход или вход снимает флаг
    firstLogin("engineer@demo.example"); // тоже без Telegram
    expect(await screen.findByRole("heading", { name: TITLE })).toBeInTheDocument();
    expect(Object.keys(window.sessionStorage).join()).not.toMatch(/demo/);
  });
});

describe("Строка про Telegram на «Главной»", () => {
  const NOTE =
    "Сигналы о запросах с сайта, за которые отвечаете вы, приходят на почту и в колокольчик.";

  function settings(patch: Record<string, unknown>) {
    server.use(
      http.get("*/me/notification-settings", () =>
        HttpResponse.json({
          telegram_linked: false,
          notify_leads: true,
          notify_system: true,
          ...patch,
        }),
      ),
    );
  }

  async function home(email: string) {
    signInAs(email);
    renderApp("/dashboard/queue");
    await screen.findByRole("button", { name: "Помощь (клавиша ?)" });
  }

  it("получателю запросов с сайта без Telegram — строка со ссылкой в Профиль → Telegram, без крестика", async () => {
    settings({});
    await home("manager@demo.example");
    const note = await screen.findByRole("note");
    expect(within(note).getByText(NOTE)).toBeInTheDocument();
    expect(within(note).getByRole("link", { name: "Привязать Telegram" })).toHaveAttribute(
      "href",
      "/me?part=notifications",
    );
    expect(within(note).queryByRole("button")).toBeNull();
  });

  it("Telegram помечен «не доходит» — строка есть", async () => {
    settings({ telegram_linked: true, delivery_failed_at: "2026-12-10T09:00:00Z" });
    await home("manager@demo.example");
    expect(await screen.findByText(NOTE)).toBeInTheDocument();
  });

  it("Telegram привязан и доходит — строки нет", async () => {
    settings({ telegram_linked: true });
    await home("manager@demo.example");
    await waitFor(() => {
      expect(screen.queryByText(NOTE)).toBeNull();
    });
  });

  it("запросы с сайта сотруднику не приходят (сигналы выключены) — строки нет", async () => {
    settings({ notify_leads: false });
    await home("manager@demo.example");
    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(screen.queryByText(NOTE)).toBeNull();
  });

  it("не получатель запросов (нет права на лиды) — строки нет", async () => {
    settings({});
    await home("accountant@demo.example");
    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(screen.queryByText(NOTE)).toBeNull();
  });

  it("«Начало работы» и пустая «Главная» кнопки «Подключить уведомления на телефон» не содержат", async () => {
    settings({});
    await home("manager@demo.example");
    expect(screen.queryByRole("button", { name: "Подключить уведомления на телефон" })).toBeNull();
  });
});
