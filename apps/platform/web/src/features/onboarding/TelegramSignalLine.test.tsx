import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, delay, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../app/shell/panelsStore";
import { endSession } from "../../mocks/mockSession";
import i18n from "../../shared/i18n";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";
import { setViewportWidth } from "../../test/viewport";

const NO_RESPONSIBLE =
  "За первый контакт никто не отвечает: сигнал о запросе с сайта получает владелец платформы.";
const INVITED =
  "Ответственный за первый контакт назначен, но ещё не входил в Платформу: сигнал о запросе с сайта получает владелец платформы.";
const LINE = "Сигнал о новом запросе с сайта не доходит в Telegram тому, кто должен его получить.";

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

function signal(body: Record<string, unknown> | "error" | "slow", counter?: { n: number }) {
  server.use(
    http.get("*/admin/telegram/web-lead-signal", async () => {
      if (counter) counter.n += 1;
      if (body === "error") {
        return HttpResponse.json({ code: "INTERNAL_ERROR", message: "x" }, { status: 500 });
      }
      if (body === "slow") await delay(400);
      return HttpResponse.json(
        body === "slow" ? { web_lead_reaches_nobody: true, recipients: 2, in_telegram: 0 } : body,
      );
    }),
  );
}

async function home(email: string) {
  signInAs(email);
  renderApp("/dashboard/queue");
  await screen.findByRole("button", { name: "Помощь (клавиша ?)" });
}

describe("Строка администратора на «Главной»: сигнал не доходит в Telegram", () => {
  it("администратору при web_lead_reaches_nobody = true — жёлтая строка со ссылкой «Сотрудники», без крестика", async () => {
    signal({ web_lead_reaches_nobody: true, recipients: 3, in_telegram: 0 });
    await home("admin@demo.example");
    const line = (await screen.findByText(LINE)).closest("[role=note]") as HTMLElement;
    expect(line).toHaveClass("pf-tg-nudge--warn");
    expect(within(line).getByRole("link", { name: "Сотрудники" })).toHaveAttribute(
      "href",
      "/admin/org?view=list&telegram=failing",
    );
    expect(within(line).queryByRole("button")).toBeNull();
  });

  it("нет ответственного за первый контакт — причина и действие «Назначить», вместо строки про Telegram", async () => {
    signal({ web_lead_reaches_nobody: true, recipients: 1, in_telegram: 0, no_responsible: true });
    await home("admin@demo.example");
    const line = (await screen.findByText(NO_RESPONSIBLE)).closest("[role=note]") as HTMLElement;
    expect(
      within(line).getByRole("link", { name: "Назначить ответственного за первый контакт" }),
    ).toHaveAttribute("href", "/admin/zones");
    expect(screen.queryByText(LINE)).toBeNull();
  });

  it("назначенный ещё не входил — причина названа так, действие то же", async () => {
    signal({
      web_lead_reaches_nobody: false,
      recipients: 1,
      in_telegram: 1,
      no_responsible: true,
      responsible_invited: true,
    });
    await home("admin@demo.example");
    const line = (await screen.findByText(INVITED)).closest("[role=note]") as HTMLElement;
    expect(within(line).getByRole("link")).toHaveAttribute("href", "/admin/zones");
    expect(screen.queryByText(NO_RESPONSIBLE)).toBeNull();
  });

  it("нет ответственного, а Telegram у владельца работает — строка всё равно есть", async () => {
    signal({ web_lead_reaches_nobody: false, recipients: 1, in_telegram: 1, no_responsible: true });
    await home("admin@demo.example");
    expect(await screen.findByText(NO_RESPONSIBLE)).toBeInTheDocument();
  });

  it("при web_lead_reaches_nobody = false строки нет", async () => {
    const calls = { n: 0 };
    signal({ web_lead_reaches_nobody: false, recipients: 3, in_telegram: 2 }, calls);
    await home("admin@demo.example");
    await waitFor(() => {
      expect(calls.n).toBeGreaterThan(0);
    });
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(screen.queryByText(LINE)).toBeNull();
  });

  it("не администратору строки нет и запрос не уходит", async () => {
    const calls = { n: 0 };
    signal({ web_lead_reaches_nobody: true, recipients: 3, in_telegram: 0 }, calls);
    await home("manager@demo.example");
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(screen.queryByText(LINE)).toBeNull();
    expect(calls.n).toBe(0);
  });

  it("пока данные грузятся — строки нет, потом она появляется", async () => {
    signal("slow");
    await home("admin@demo.example");
    expect(screen.queryByText(LINE)).toBeNull();
    expect(await screen.findByText(LINE)).toBeInTheDocument();
  });

  it("запрос упал — строки и сообщения об ошибке нет", async () => {
    const calls = { n: 0 };
    signal("error", calls);
    await home("admin@demo.example");
    await waitFor(() => {
      expect(calls.n).toBeGreaterThan(0);
    });
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(screen.queryByText(LINE)).toBeNull();
    expect(screen.queryByText(/Не удалось/)).toBeNull();
  });

  it("у администратора с личной серой строкой жёлтая стоит выше", async () => {
    signal({ web_lead_reaches_nobody: true, recipients: 1, in_telegram: 0 });
    server.use(
      http.get("*/me/notification-settings", () =>
        HttpResponse.json({ telegram_linked: false, notify_leads: true, notify_system: true }),
      ),
    );
    await home("all@demo.example"); // и администратор, и получатель запросов с сайта
    const own = await screen.findByText(
      "Сигналы о запросах с сайта, за которые отвечаете вы, приходят на почту и в колокольчик.",
    );
    const warn = await screen.findByText(LINE);
    expect(warn.compareDocumentPosition(own) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
