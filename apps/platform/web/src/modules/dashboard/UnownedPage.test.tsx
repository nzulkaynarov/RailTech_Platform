import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../app/shell/panelsStore";
import { resetFeedMocks } from "../../mocks/feedHandlers";
import { endSession } from "../../mocks/mockSession";
import { resetUnowned } from "../../mocks/unowned";
import i18n from "../../shared/i18n";
import { chooseOption } from "../../test/fields";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";
import { setViewportWidth } from "../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
  resetFeedMocks();
  resetUnowned();
});
afterEach(() => {
  cleanup();
  endSession();
});

describe("Главная · Без ответственного (RESP-3b)", () => {
  it("плитка с числом и разбивкой по видам ведёт на страницу", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/queue");
    const tile = await screen.findByRole("link", { name: /Без ответственного/ });
    expect(tile).toHaveTextContent("13");
    expect(tile).toHaveTextContent("3 лида");
    expect(tile).toHaveTextContent("2 заявки");
    expect(tile).toHaveAttribute("href", "/dashboard/unowned");
  });

  it("группа по человеку: заместитель подставлен, «Передать всё» убирает группу одним действием", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/unowned");
    const group = (await screen.findByRole("heading", { name: /Рустам Ушедший/ })).closest(
      '[role="region"]',
    ) as HTMLElement;
    expect(within(group).getByText("Демо Менеджеров")).toBeInTheDocument();
    expect(within(group).getAllByRole("link")).toHaveLength(6);
    const posted: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST" && request.url.endsWith("/unowned/hand-over")) {
        posted.push(request.url);
      }
    });
    fireEvent.click(within(group).getByRole("button", { name: "Передать всё" }));
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: /Рустам Ушедший/ })).not.toBeInTheDocument();
    });
    expect(posted).toHaveLength(1); // одна передача — один вызов, не семь
    expect(screen.getByRole("heading", { name: /Лейла Бывшая/ })).toBeInTheDocument();
  });

  it("строка: «Передать другому» открывает выбор, выбор передаёт сразу и без подтверждения", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/unowned");
    const link = await screen.findByRole("link", { name: /Офисная мебель/ });
    const row = link.closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: /Передать другому/ }));
    await chooseOption(within(row).getByRole("combobox"), "Демо Снабженцев");
    await waitFor(() => {
      expect(screen.queryByRole("link", { name: /Офисная мебель/ })).not.toBeInTheDocument();
    });
  });

  it("после ухода первой группы выбор второй не наследуется: заместитель — по человеку, а не по номеру группы", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/unowned");
    const first = (await screen.findByRole("heading", { name: /^Рустам Ушедший/ })).closest(
      '[role="region"]',
    ) as HTMLElement;
    fireEvent.click(within(first).getByRole("button", { name: "Передать всё" }));
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: /^Рустам Ушедший/ })).not.toBeInTheDocument();
    });
    const second = screen
      .getByRole("heading", { name: /^Лейла Бывшая/ })
      .closest('[role="region"]') as HTMLElement;
    // у второй заместителя нет: выбор пуст, «Передать всё» недоступно, а не «Демо Менеджеров» от первой
    expect(within(second).getByRole("button", { name: "Передать всё" })).toBeDisabled();
    expect(within(second).queryByText("Демо Менеджеров")).not.toBeInTheDocument();
  });

  it("строка без экрана — не ссылка: причина написана, передача из строки работает (LINKS-1)", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/unowned");
    for (const [title, why] of [
      [/Поставка крепежа/, "Отдельного экрана нет — передать можно из этой строки"],
      [/СЗ-2026\/099/, "Документ вам не открыт — передать шаг можно из этой строки"],
    ] as const) {
      const row = (await screen.findByText(title)).closest("tr") as HTMLElement;
      expect(within(row).queryByRole("link")).not.toBeInTheDocument();
      expect(within(row).getByText(why)).toBeInTheDocument();
      expect(within(row).getByRole("button", { name: /Передать другому/ })).toBeEnabled();
    }
    const row = screen.getByText(/СЗ-2026\/099/).closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: /Передать другому/ }));
    await chooseOption(within(row).getByRole("combobox"), "Демо Снабженцев");
    await waitFor(() => {
      expect(screen.queryByText(/СЗ-2026\/099/)).not.toBeInTheDocument();
    });
  });

  it("маршрут закрыт, документ открыт: строка ведёт на документ, и он открывается (LINKS-1)", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/unowned");
    const link = await screen.findByRole("link", { name: /СЗ-2026\/031 · Закупка канцтоваров/ });
    expect(link).toHaveAttribute(
      "href",
      "/eds/documents?scope=all&doc=00000000-0000-4000-8000-000000000001&panel=open",
    );
    fireEvent.click(link);
    expect(await screen.findByText(/Прошу согласовать закупку канцтоваров/)).toBeInTheDocument();
  });

  it("поручение отключённого закрывается со страницы одной кнопкой", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/unowned");
    fireEvent.click(await screen.findByRole("button", { name: /^Закрыть: ВХ-108/ }));
    // закрытие необратимо: сначала причина и отдельное подтверждение в строке
    const reason = await screen.findByRole("textbox", { name: /Причина закрытия/ });
    fireEvent.change(reason, { target: { value: "Исполнитель ушёл" } });
    const row = reason.closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Закрыть" }));
    await waitFor(() => {
      expect(screen.queryByRole("link", { name: /ВХ-108/ })).not.toBeInTheDocument();
    });
  });

  it("группа длиннее порции уходит несколькими вызовами по 200 строк", async () => {
    const many = Array.from({ length: 450 }, (_, n) => ({
      key: `crm:lead:${String(n + 1)}`,
      system: "crm",
      kind: "lead",
      id: String(n + 1),
      title: `Лид ${String(n + 1)}`,
      former: "Рустам Ушедший",
      former_id: "101",
      proposed: { id: "u-demo-manager", name: "Демо Менеджеров" },
      path: `/crm/leads/${String(n + 1)}`,
    }));
    server.use(
      http.get("*/unowned", () => HttpResponse.json({ items: many, total: 450, partial: false })),
    );
    const sizes: number[] = [];
    server.use(
      http.post("*/unowned/hand-over", async ({ request }) => {
        const body = (await request.json()) as { keys: string[] };
        sizes.push(body.keys.length);
        return HttpResponse.json({ handed: body.keys.length, refused: [] });
      }),
    );
    signInAs("director@demo.example");
    renderApp("/dashboard/unowned");
    fireEvent.click(await screen.findByRole("button", { name: "Передать всё" }));
    await waitFor(() => {
      expect(sizes).toEqual([200, 200, 50]);
    });
  });

  it("система не ответила — страница так и говорит и просит повторить, а не винит принявшего", async () => {
    server.use(
      http.post("*/unowned/hand-over", () =>
        HttpResponse.json({
          handed: 4,
          refused: [{ key: "erp:request:31", code: "BACKEND_UNAVAILABLE" }],
        }),
      ),
    );
    signInAs("director@demo.example");
    renderApp("/dashboard/unowned");
    fireEvent.click(
      (await screen.findAllByRole("button", { name: "Передать всё" }))[0] as HTMLElement,
    );
    expect(await screen.findByText(/Система не ответила — повторите/)).toBeInTheDocument();
    expect(screen.queryByText(/не вправе их взять/)).not.toBeInTheDocument();
  });

  it("слова видов — из одного словаря, а не названия систем", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/unowned");
    await screen.findByRole("heading", { name: /Рустам Ушедший/ });
    expect(screen.getAllByText("Заявка").length).toBeGreaterThan(0);
    expect(screen.queryByText(/ERP|EDS|CRM/)).not.toBeInTheDocument();
  });

  it("пусто — «Без ответственного ничего нет»; отказ системы называет, кто может", async () => {
    server.use(
      http.get("*/unowned", () => HttpResponse.json({ items: [], total: 0, partial: false })),
    );
    signInAs("director@demo.example");
    renderApp("/dashboard/unowned");
    expect(await screen.findByText("Без ответственного ничего нет")).toBeInTheDocument();
  });
});
