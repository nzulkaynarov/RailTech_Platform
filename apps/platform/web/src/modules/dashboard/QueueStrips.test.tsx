import { act, cleanup, screen, waitFor } from "@testing-library/react";
import { HttpResponse, delay, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../app/shell/panelsStore";
import { endSession } from "../../mocks/mockSession";
import i18n from "../../shared/i18n";
import { SETUP_WAIT_MS } from "../../shared/lib/useLateArrival";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";
import { setViewportWidth } from "../../test/viewport";

/** HOME-SHIFT-1: сообщения над «Что ждёт вас» — успели к показу сверху, опоздали — со следующего перехода. */
const SIGNAL =
  "Сигнал о новом запросе с сайта не доходит в Telegram тому, кто должен его получить.";
const NUDGE =
  "Сигналы о запросах с сайта, за которые отвечаете вы, приходят на почту и в колокольчик.";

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

/** `later` — задержка повторных чтений: кэш теста не держит ответ между экранами. */
function strips(wait: number, later = wait) {
  const calls = { signal: 0, settings: 0 };
  server.use(
    http.get("*/admin/telegram/web-lead-signal", async () => {
      calls.signal += 1;
      await delay(calls.signal === 1 ? wait : later);
      return HttpResponse.json({
        web_lead_reaches_nobody: true,
        recipients: 1,
        in_telegram: 0,
      });
    }),
    http.get("*/me/notification-settings", async () => {
      calls.settings += 1;
      await delay(calls.settings === 1 ? wait : later);
      return HttpResponse.json({ telegram_linked: false, notify_leads: true, notify_system: true });
    }),
  );
}

const follows = (first: Element, second: Element) =>
  Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);

async function home() {
  signInAs("all@demo.example"); // и администратор, и получатель запросов с сайта
  renderApp("/dashboard/queue");
  const title = await screen.findByRole(
    "heading",
    { level: 2, name: "Что ждёт вас" },
    { timeout: 5000 },
  );
  const signal = await screen.findByText(SIGNAL, undefined, { timeout: 8000 });
  const nudge = await screen.findByText(NUDGE, undefined, { timeout: 8000 });
  return { title, signal, nudge };
}

describe("Полосы «Главной» и поздний ответ", () => {
  it("ответы в пределах ожидания: полосы над очередью в прежнем порядке", async () => {
    strips(50);
    const { title, signal, nudge } = await home();
    expect(follows(signal, nudge)).toBe(true);
    expect(follows(nudge, title)).toBe(true);
  });

  it("ответы позже предела: на показанном экране полос нет, на следующем переходе — над очередью", async () => {
    strips(SETUP_WAIT_MS + 800, 50);
    signInAs("all@demo.example");
    const { router } = renderApp("/dashboard/queue");
    await screen.findByRole("heading", { level: 2, name: "Что ждёт вас" }, { timeout: 5000 });
    // сначала экран открывается без них (вне `act`: внутри него React не перерисовывает до конца ожидания)
    await waitFor(
      () => {
        expect(document.querySelector(".pf-queue-page.pf-held")).toBeNull();
      },
      { timeout: 5000 },
    );
    // ответы уже пришли, а на открытый экран ничего не вставлено — ни сверху, ни под очередью
    await act(async () => {
      // дольше задержки ответов: заголовок в jsdom виден сразу, а не после ожидания оболочки
      await new Promise((resolve) => setTimeout(resolve, SETUP_WAIT_MS + 1600));
    });
    expect(screen.queryByText(SIGNAL)).toBeNull();
    expect(screen.queryByText(NUDGE)).toBeNull();
    await act(async () => {
      await router.navigate("/me");
    });
    await act(async () => {
      await router.navigate("/dashboard/queue");
    });
    const signal = await screen.findByText(SIGNAL, undefined, { timeout: 5000 });
    const title = await screen.findByRole("heading", { level: 2, name: "Что ждёт вас" });
    expect(follows(signal, title)).toBe(true);
  }, 20_000);

  it("первый ответ полный, повторный частичный: плашка о неполных данных стоит над списком", async () => {
    let calls = 0;
    server.use(
      http.get("*/api/v1/queue", () => {
        calls += 1;
        return HttpResponse.json({
          items: [],
          truncated: false,
          sources: { crm: "ok", erp: calls === 1 ? "ok" : "unavailable" },
        });
      }),
    );
    signInAs("all@demo.example");
    const { queryClient } = renderApp("/dashboard/queue");
    const title = await screen.findByRole("heading", { level: 2, name: "Что ждёт вас" });
    expect(screen.queryByRole("button", { name: "Повторить" })).toBeNull();
    await queryClient.invalidateQueries();
    await waitFor(
      () => {
        expect(screen.getByRole("button", { name: "Повторить" })).toBeInTheDocument();
      },
      { timeout: 8000 },
    );
    const banner = screen.getByRole("button", { name: "Повторить" });
    expect(follows(banner, title)).toBe(true);
  }, 20_000);
});
