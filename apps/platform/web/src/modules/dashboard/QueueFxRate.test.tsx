import { cleanup, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { endSession } from "../../mocks/mockSession";
import i18n from "../../shared/i18n";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";

/** FX-RETRY-1: строка «курс не обновляется» — тем, кто может ввести курс, и пока причина есть. */
const AHEAD = /Курс не обновляется\. Последний — .*цены в валюте не посчитаются\./;
const STOPPED = /Курс не обновляется\. Последний — .*цены в валюте не считаются с /;

let notice: {
  last_rate_date: string;
  stops_on: string;
  stopped: boolean;
  currencies: string[];
} | null;
let calls: number;

beforeEach(() => {
  window.localStorage.clear();
  void i18n.changeLanguage("ru");
  notice = { last_rate_date: "2026-10-24", stops_on: "2026-11-01", stopped: false, currencies: [] };
  calls = 0;
  server.use(
    http.get("*/admin/company/fx-rate/notice", () => {
      calls += 1;
      return HttpResponse.json({ notice });
    }),
  );
});
afterEach(() => {
  cleanup();
  endSession();
});

async function open(email: string) {
  signInAs(email);
  const app = renderApp("/dashboard/queue");
  await screen.findByRole("heading", { level: 2, name: "Что ждёт вас" }, { timeout: 5000 });
  return app;
}

describe("Строка о курсе на «Задачах»", () => {
  it("тому, кто может ввести курс: две даты и ссылка на ввод; после ввода уходит", async () => {
    const { queryClient } = await open("director@demo.example");
    expect(await screen.findByText(AHEAD)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ввести курс" })).toHaveAttribute(
      "href",
      "/admin/taxes",
    );
    notice = null;
    await queryClient.invalidateQueries();
    await waitFor(() => {
      expect(screen.queryByText(AHEAD)).toBeNull();
    });
  });

  it("расчёты уже остановились — строка говорит об этом", async () => {
    notice = {
      last_rate_date: "2026-10-10",
      stops_on: "2026-10-18",
      stopped: true,
      currencies: [],
    };
    await open("director@demo.example");
    expect(await screen.findByText(STOPPED)).toBeInTheDocument();
  });

  it("затронуты не все валюты — строка называет их коды", async () => {
    notice = {
      last_rate_date: "2026-10-24",
      stops_on: "2026-11-01",
      stopped: false,
      currencies: ["EUR", "RUB"],
    };
    await open("director@demo.example");
    expect(await screen.findByText(/Курс не обновляется: EUR, RUB\./)).toBeInTheDocument();
  });

  it.each([
    ["сервер отвечает 500", () => HttpResponse.json({ code: "INTERNAL" }, { status: 500 })],
    ["сеть не отвечает", () => HttpResponse.error()],
  ])("%s: «Задачи» работают, ни строки, ни текста ошибки", async (_case, answer) => {
    server.use(
      http.get("*/admin/company/fx-rate/notice", () => {
        calls += 1;
        return answer();
      }),
    );
    await open("director@demo.example");
    await waitFor(() => {
      expect(calls).toBeGreaterThan(0);
    });
    expect((await screen.findAllByRole("listitem")).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Курс не обновляется/)).toBeNull();
    expect(screen.queryByRole("link", { name: "Ввести курс" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText(/ошибк|не удалось/i)).toBeNull();
  });

  it("без права ввести курс строки нет и запроса нет", async () => {
    await open("manager@demo.example");
    expect(screen.queryByText(AHEAD)).toBeNull();
    expect(calls).toBe(0);
  });
});
