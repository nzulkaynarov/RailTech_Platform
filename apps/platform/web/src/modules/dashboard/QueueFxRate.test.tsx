import { cleanup, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { endSession } from "../../mocks/mockSession";
import i18n from "../../shared/i18n";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";

/** FX-RETRY-1: строка «курс не загружается» — тем, кто может ввести курс, и пока причина есть. */
const AHEAD = /Курс ЦБ не загружается\. Последний курс — .*цены в валюте не посчитаются\./;
const STOPPED = /Курс ЦБ не загружается\. Последний курс — .*цены в валюте не считаются с /;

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
    expect(await screen.findByText(/Не обновлён курс EUR, RUB, /)).toBeInTheDocument();
  });

  it("без права ввести курс строки нет и запроса нет", async () => {
    await open("manager@demo.example");
    expect(screen.queryByText(AHEAD)).toBeNull();
    expect(calls).toBe(0);
  });
});
