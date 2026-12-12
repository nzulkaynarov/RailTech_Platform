import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../app/shell/panelsStore";
import { closeMockNotifications } from "../../mocks/bellClosed";
import { readRoles, writeRoles } from "../../mocks/fixtures/roles";
import { pushMockNotification, resetFeedMocks } from "../../mocks/feedHandlers";
import { endSession } from "../../mocks/mockSession";
import i18n from "../../shared/i18n";
import { renderApp, signInAs } from "../../test/renderApp";
import { server } from "../../test/server";
import { setViewportWidth } from "../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
  resetFeedMocks();
});
afterEach(() => {
  endSession();
});

async function openBell(name = /^Центр уведомлений/) {
  const bell = await screen.findByRole("button", { name });
  fireEvent.click(bell);
  return screen.findByRole("dialog", { name: "Центр уведомлений" });
}

/** Пункт открытого выпадающего списка antd по подписи. */
/** Пункт типа в шторке: «Клиенты» или «Клиенты · 2» (число непрочитанных). */
async function option(label: string): Promise<Element> {
  return waitFor(() => {
    const found = document.querySelector(
      `.ant-select-item-option[title="${label}"], .ant-select-item-option[title^="${label} · "]`,
    );
    expect(found).not.toBeNull();
    return found as Element;
  });
}

describe("Центр уведомлений", () => {
  it("колокольчик показывает число непрочитанных, окно — фильтры и список", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/queue");

    expect(
      await screen.findByRole("button", { name: "Центр уведомлений, 3 новых" }),
    ).toBeInTheDocument();
    const center = await openBell(/^Центр уведомлений, 3 новых/);

    expect(within(center).getByText("Требуют действия (2)")).toBeInTheDocument();
    expect(within(center).getByText("Все")).toBeInTheDocument();

    const list = await within(center).findByRole("list", { name: "Уведомления" });
    // По умолчанию — «Все»: 7 уведомлений, непрочитанные выше прочитанных
    expect(within(list).getAllByRole("listitem")).toHaveLength(7);
    expect(within(list).getAllByRole("listitem")[0]).toHaveTextContent("Новое");

    // «Требуют действия» оставляет непрочитанные решения
    fireEvent.click(within(center).getByText("Требуют действия (2)"));
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);
    fireEvent.click(within(center).getByText("Все"));

    // непрочитанное помечено словом, не только цветом; у договора и счёта есть экраны (D2-4, D2-5): ссылки, а не «Где посмотреть»
    expect(within(list).queryAllByRole("button", { name: /Где посмотреть/ })).toHaveLength(0);
    const first = within(list).getByRole("link", { name: /ДОГ-2026\/091/ });
    expect(first).toHaveTextContent("Новое: Клиент согласовал проект договора ДОГ-2026/091");
    expect(first).toHaveAttribute("href", expect.stringContaining("/eds/projects/"));
  });

  // КОЛОКОЛ-1: решение принято — строка закрыта (читана), из «Требуют действия» уходит, из ленты не пропадает
  it("решённое КП уходит из «Требуют действия» и остаётся в ленте прочитанным", async () => {
    closeMockNotifications("КП-2026/118");
    signInAs("director@demo.example");
    renderApp("/dashboard/queue");
    const center = await openBell(/^Центр уведомлений, 2 новых/);

    expect(within(center).getByText("Требуют действия (1)")).toBeInTheDocument();
    const list = await within(center).findByRole("list", { name: "Уведомления" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(7);
    const done = within(list).getByRole("link", { name: /КП-2026\/118 ждёт/ });
    expect(done).not.toHaveTextContent("Новое");

    fireEvent.click(within(center).getByText("Требуют действия (1)"));
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
    expect(within(list).queryByText(/КП-2026\/118 ждёт/)).toBeNull();
  });

  it("подпись договора закрывает его строку «Подпишите» в колокольчике", async () => {
    pushMockNotification({
      tab: "decisions",
      needs_action: true,
      title: "Подпишите: Договор CT-2026-014",
      object: { kind: "contract", number: "CT-2026-014", path: "/eds/projects/CT-2026-014" },
    });
    signInAs("director@demo.example");
    renderApp("/dashboard/queue");
    const before = await openBell(/^Центр уведомлений, 4 новых/);
    expect(within(before).getByText("Требуют действия (3)")).toBeInTheDocument();
    cleanup();

    const done = await fetch(
      "/api/v1/eds/signing-approvals/d1a00000-0000-4000-8000-000000000001/decision",
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ decision: "approve" }),
      },
    );
    expect(done.status).toBe(204);
    renderApp("/dashboard/queue");
    const after = await openBell(/^Центр уведомлений, 3 новых/);
    expect(within(after).getByText("Требуют действия (2)")).toBeInTheDocument();
  });

  it("у юриста виза — в «Требуют действия»; после визы строка прочитана и счётчика нет", async () => {
    const visa = {
      tab: "decisions",
      needs_action: true,
      title: "Нужна виза: Договор ДОГ-2026/091",
      object: {
        kind: "contract",
        number: "ДОГ-2026/091",
        path: "/eds/projects/%D0%9F%D0%A0-2026-097",
      },
    } as const;
    pushMockNotification(visa);
    signInAs("lawyer@demo.example");
    renderApp("/dashboard/queue");
    const center = await openBell(/^Центр уведомлений, 1 новых?/);
    expect(within(center).getByText("Требуют действия (1)")).toBeInTheDocument();
    cleanup();

    closeMockNotifications("ДОГ-2026/091");
    renderApp("/dashboard/queue");
    const after = await openBell(/^Центр уведомлений$/);
    expect(await within(after).findByText("Требуют действия")).toBeInTheDocument();
    expect(within(after).queryByText("Требуют действия (1)")).toBeNull();
    expect(await within(after).findByText(/Нужна виза: Договор ДОГ-2026\/091/)).toBeInTheDocument();
  });

  it("фильтр «Клиенты» оставляет только свои уведомления", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/queue");
    const center = await openBell();

    fireEvent.click(within(center).getByText("Все"));
    fireEvent.mouseDown(within(center).getByRole("combobox", { name: "Тип уведомлений" }));
    fireEvent.click(await option("Клиенты"));

    const list = await within(center).findByRole("list", { name: "Уведомления" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);
    expect(within(list).queryByText(/КП-2026\/118 ждёт/)).toBeNull();
  });

  it("клик по уведомлению об объекте с экраном: отмечает прочитанным и открывает объект с боковым окном", async () => {
    server.use(
      http.get("*/notifications", () =>
        HttpResponse.json({
          items: [
            {
              id: "eds:letter:1",
              tab: "decisions",
              title: "Письмо ВХ-104/26 ждёт резолюции",
              created_at: new Date().toISOString(),
              read: false,
              object: {
                kind: "letter",
                number: "ВХ-104/26",
                path: "/eds/inbox/%D0%92%D0%A5-104%2F26?panel=open&tab=resolution",
              },
            },
          ],
          next_cursor: null,
          unread_count: 1,
          sources: { crm: "ok", erp: "ok" },
        }),
      ),
    );
    signInAs("director@demo.example");
    const { router } = renderApp("/dashboard/queue");
    const center = await openBell();
    const requests: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST") requests.push(new URL(request.url).pathname);
    });

    fireEvent.click(await within(center).findByRole("link", { name: /Письмо ВХ-104\/26 ждёт/ }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/eds/inbox/%D0%92%D0%A5-104%2F26");
    });
    expect(router.state.location.search).toBe("?panel=open&tab=resolution");
    await waitFor(() => {
      expect(requests).toContain("/api/v1/notifications/eds:letter:1/read");
    });
    server.events.removeAllListeners();
  });

  it.each([
    [
      "director@demo.example",
      /Письмо ВХ-104\/26 ждёт резолюции/,
      "/eds/inbox/%D0%92%D0%A5-104%2F26",
      "?panel=open&tab=resolution",
    ],
    [
      "director@demo.example",
      /КП-2026\/118 ждёт вашего согласования/,
      "/eds/drafts/%D0%9A%D0%9F-2026%2F118",
      "?panel=open&tab=approve",
    ],
    [
      "director@demo.example",
      /СЗ-2026\/031 на согласовании/,
      "/eds/approvals/%D0%A1%D0%97-2026%2F031",
      "?panel=open&tab=agree",
    ],
    [
      "manager@demo.example",
      /Лид L-2041 просит КП/,
      "/crm/leads",
      "?lead=L-2041&panel=open&tab=dialog",
    ],
  ])(
    "%s: «%s» открывает объект и вкладку решения, без «Где посмотреть» (D1-6)",
    async (email, title, pathname, search) => {
      signInAs(email);
      const { router } = renderApp("/dashboard/queue");
      const center = await openBell();

      fireEvent.click(within(center).getByText("Все"));

      expect(
        within(center).queryByRole("button", {
          name: /^Где посмотреть: .*(ВХ-104|КП-2026\/118|СЗ-2026|L-2041)/,
        }),
      ).toBeNull();
      fireEvent.click(await within(center).findByRole("link", { name: title }));

      await waitFor(() => {
        expect(router.state.location.pathname).toBe(pathname);
      });
      expect(router.state.location.search).toBe(search);
    },
  );

  it("«Отметить все прочитанными» сбрасывает счётчик и подсветку", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/queue");
    const center = await openBell(/^Центр уведомлений, 3 новых/);

    fireEvent.click(within(center).getByRole("button", { name: "Отметить все прочитанными" }));

    expect(await screen.findByRole("button", { name: "Центр уведомлений" })).toBeInTheDocument();
    await waitFor(() => {
      expect(within(center).queryByText(/Новое:/)).toBeNull();
    });
    expect(
      within(center).getByRole("button", { name: "Отметить все прочитанными" }),
    ).toBeDisabled();
  });

  it("сотрудник без «Моей очереди» видит в колокольчике адресованные ему уведомления", async () => {
    // роль «Лиды + Органайзер»: лиды есть, раздела «Моя очередь» нет
    writeRoles(
      readRoles().map((role) => {
        if (role.code !== "tpl:REGISTRAR") return role;
        const access = Object.fromEntries(
          Object.entries(role.access).filter(([resource]) => resource !== "dashboard.queue"),
        );
        return { ...role, access };
      }),
    );
    pushMockNotification({
      tab: "clients",
      title: "Новый запрос с сайта",
      object: { kind: "lead", number: "L-2050", path: "/crm/leads?lead=L-2050" },
    });
    let asked = 0;
    server.events.on("request:start", ({ request }) => {
      if (new URL(request.url).pathname.endsWith("/notifications")) asked += 1;
    });
    signInAs("registrar@demo.example");
    renderApp("/crm/leads");
    const center = await openBell(/^Центр уведомлений, 1 нов/);

    expect(asked).toBeGreaterThan(0);
    expect(await within(center).findByText(/Новый запрос с сайта/)).toBeInTheDocument();
    expect(within(center).queryByText("Новых уведомлений нет")).toBeNull();
  });

  it("нет уведомлений — пустое состояние словами", async () => {
    signInAs("engineer@demo.example");
    renderApp("/dashboard/queue");
    const center = await openBell();

    expect(within(center).getByText("Новых уведомлений нет")).toBeInTheDocument();
    expect(
      within(center).getByText(/Решения, сообщения клиентов и системные события/),
    ).toBeInTheDocument();
  });

  it("Раздел «Операции» не отвечает: окно показывает плашку, а не пустоту", async () => {
    server.use(
      http.get("*/notifications", () =>
        HttpResponse.json({
          items: [],
          next_cursor: null,
          unread_count: 0,
          sources: { crm: "ok", erp: "unavailable" },
        }),
      ),
    );
    signInAs("director@demo.example");
    renderApp("/dashboard/queue");
    const center = await openBell();

    expect(
      await within(center).findByText("Часть данных не загрузилась. Повторите позже."),
    ).toBeInTheDocument();
  });

  it("сбой запроса: «Не удалось загрузить» и «Повторить»", async () => {
    server.use(
      http.get("*/notifications", () =>
        HttpResponse.json(
          { code: "INTERNAL_ERROR", message: "Ошибка сервера.", source: "bff" },
          { status: 500 },
        ),
      ),
    );
    signInAs("director@demo.example");
    renderApp("/dashboard/queue");
    const center = await openBell();

    expect(await within(center).findByText("Не удалось загрузить уведомления")).toBeInTheDocument();
    expect(within(center).getByRole("button", { name: "Повторить" })).toBeInTheDocument();
  });

  it("сегмент «Все» отображает полный список уведомлений прямо в шторке без деструктивного редиректа", async () => {
    signInAs("director@demo.example");
    const { router } = renderApp("/crm/leads");
    const center = await openBell();

    expect(within(center).queryByRole("link", { name: "Все уведомления" })).toBeNull();

    fireEvent.click(within(center).getByText("Все"));

    expect(router.state.location.pathname).toBe("/crm/leads");
    const list = await within(center).findByRole("list", { name: "Уведомления" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(7);
    expect(within(list).getByText(/КП-2026\/118 ждёт/)).toBeInTheDocument();
  });
});

describe("Боковое окно «Сегодня»", () => {
  it("лента событий компании: кто, что, модуль и время", async () => {
    signInAs("director@demo.example");
    renderApp("/dashboard/queue?panel=open");

    const panel = await screen.findByRole("complementary", { name: "Боковое окно" });
    const feed = await within(panel).findByRole("list", { name: "События за сегодня" });
    expect(within(feed).getAllByRole("listitem")).toHaveLength(4);
    expect(within(feed).getByText("Демо Бухгалтерова (бухгалтер)")).toBeInTheDocument();
    expect(within(feed).getByText(/подтвердила оплату по ПР-2026-099/)).toBeInTheDocument();
  });

  it("административные события ERP — словами на языке сотрудника, не сырым глаголом (O-5)", async () => {
    const item = (id: string, code: string, text: string) => ({
      id,
      actor: { id: "", name: "Система", initials: "С" },
      text,
      code,
      module: "erp",
      at: new Date().toISOString(),
    });
    server.use(
      http.get("*/activity/today", () =>
        HttpResponse.json({
          items: [
            item("erp:1", "admin.lookup.deleted", "Deleted row text from BFF"),
            item("erp:2", "admin.email_template.created", "Created text from BFF"),
          ],
          sources: { crm: "ok", erp: "ok" },
        }),
      ),
    );
    signInAs("director@demo.example");
    renderApp("/dashboard/queue?panel=open");

    const panel = await screen.findByRole("complementary");
    const feed = await within(panel).findByRole("list", { name: "События за сегодня" });
    expect(await within(feed).findByText("Строка справочника удалена")).toBeInTheDocument();
    expect(within(feed).getByText("Шаблон письма добавлен")).toBeInTheDocument();
    expect(within(feed).queryByText(/BFF/)).not.toBeInTheDocument();
  });

  it("Раздел «Операции» не отвечает: лента пуста, но плашка объясняет почему", async () => {
    server.use(
      http.get("*/activity/today", () =>
        HttpResponse.json({ items: [], sources: { crm: "ok", erp: "unavailable" } }),
      ),
    );
    signInAs("director@demo.example");
    renderApp("/dashboard/queue?panel=open");

    const panel = await screen.findByRole("complementary", { name: "Боковое окно" });
    expect(
      await within(panel).findByText("Часть данных не загрузилась. Повторите позже."),
    ).toBeInTheDocument();
    expect(within(panel).getByText("Событий за день пока нет")).toBeInTheDocument();
  });
});
