import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { resetFeedMocks } from "../../../mocks/feedHandlers";
import { buildMe, endSession, readSession } from "../../../mocks/mockSession";
import { resetTicketsMock } from "../../../mocks/ticketsStore";
import i18n from "../../../shared/i18n";
import { renderApp, signInAs } from "../../../test/renderApp";
import { mockChecklist } from "../../../mocks/setupHandlers";
import { server } from "../../../test/server";
import { setViewportWidth } from "../../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
  resetFeedMocks();
  resetTicketsMock();
});
afterEach(() => {
  cleanup();
  endSession();
});

async function openState(email: string, path = "/admin") {
  signInAs(email);
  renderApp(path);
  return screen.findByRole("heading", { level: 1, name: "Состояние" });
}

const attention = () => screen.findByRole("region", { name: /^Требует внимания · \d+$/ });

describe("Настройки · «Состояние» (ЕВ-2а, доска 37)", () => {
  it("администратор: первый экран модуля — «Требует внимания», «Службы», «Готовность»; в меню «Состояние» первым", async () => {
    await openState("admin@demo.example");
    expect(await attention()).toBeVisible();
    expect(await screen.findByRole("region", { name: "Службы" })).toBeVisible();
    expect(await screen.findByRole("region", { name: /^Готовность · \d+ из \d+$/ })).toBeVisible();
    const menu = screen.getByRole("navigation", { name: "Разделы модуля" });
    // НАСТ-1: «Состояние», затем пять групп со всеми страницами сразу
    expect(within(menu).getAllByRole("link")[0]).toHaveTextContent("Состояние");
    expect(
      within(menu)
        .getAllByRole("group")
        .map((group) => group.querySelector("p")?.textContent),
    ).toEqual(["Люди и доступ", "Компания", "Правила работы", "Каналы и подключения", "Журнал"]);
  });

  it.each([[500], [403]])(
    "ПОДПИСЬ-1: реестр подписи не прочитан (%i) — «Права подписи» остаётся в «Готовности» со словом «Не удалось проверить»",
    async (status) => {
      server.use(
        http.get("*/setup/checklist", () => {
          const body = mockChecklist();
          // так отвечает BFF, не прочитав реестр: шаг «неизвестен», а счёт при молчащем EDS неполный
          body.wizard.steps = body.wizard.steps.map((step) =>
            step.key === "signing" ? { ...step, state: "unknown", ready: false } : step,
          );
          body.wizard.complete = status === 403;
          return HttpResponse.json(body);
        }),
      );
      await openState("admin@demo.example");
      const readiness = await screen.findByRole("region", {
        name: status === 403 ? /^Готовность · \d+ из \d+$/ : /^Готовность$/,
      });
      const row = await within(readiness).findByText("Права подписи");
      expect(row.closest("li")).toHaveTextContent("Не удалось проверить");
    },
  );

  it("постоянной строки «Внешняя проверка доступности — не подключена» нет (Л-06): служба показывает только проверенное", async () => {
    await openState("admin@demo.example");
    const services = await screen.findByRole("region", { name: "Службы" });
    expect(within(services).queryByText("Внешняя проверка доступности")).toBeNull();
    expect(within(services).queryByText(/не придёт/)).toBeNull();
  });

  it("строка «ИИ» — про модели и ключи, а не про бюджет; «Файлы и копии» — карточка хранилища (Л-02, Л-03)", async () => {
    await openState("admin@demo.example");
    const services = await screen.findByRole("region", { name: "Службы" });
    const ai = (await within(services).findByText("Модели ИИ")).closest("li") as HTMLElement;
    expect(ai).toHaveTextContent("шлюз и ключи моделей, не бюджет");
    const files = within(services)
      .getByText("Файлы и резервные копии")
      .closest("li") as HTMLElement;
    expect(files).toHaveTextContent("файлы и резервные копии");
    expect(within(services).queryByText("Резервные копии")).toBeNull();
  });

  it("«Модели ИИ» не проверены — в строке службы кнопка «Открыть «Сервисы»» к карточке", async () => {
    await openState("admin@demo.example");
    const services = await screen.findByRole("region", { name: "Службы" });
    const ai = (await within(services).findByText("Модели ИИ")).closest("li") as HTMLElement;
    expect(within(ai).getByRole("link", { name: "Открыть «Сервисы»" })).toHaveAttribute(
      "href",
      "/admin/integrations?card=models&panel=open",
    );
  });

  it("строка «Требует внимания» — из факта: полномочие подписи истекает → строка; нет такого полномочия → строки нет", async () => {
    await openState("admin@demo.example");
    const list = within(await attention());
    await waitFor(() => {
      expect(list.getByText(/Полномочие подписи истекает через \d+ дн\./)).toBeVisible();
    });
    const row = list.getByText(/Полномочие подписи истекает/).closest("li") as HTMLElement;
    expect(row).toHaveTextContent("после срока документы некому подписать");
    expect(row).not.toHaveTextContent("исправляет");
    expect(within(row).getByRole("link", { name: "Открыть «Права подписи»" })).toHaveAttribute(
      "href",
      "/admin/signing",
    );
    cleanup();

    server.use(
      http.get("*/eds/signing/authorities", () =>
        HttpResponse.json({ items: [], total: 0, limit: 50, offset: 0 }),
      ),
    );
    await openState("admin@demo.example");
    await attention();
    await waitFor(() => {
      expect(screen.queryByText(/Полномочие подписи истекает/)).toBeNull();
    });
  });

  it("курс не обновлялся → строка ведёт в «Налоги и валюты»; курс есть → строки нет", async () => {
    server.use(
      http.get("*/admin/company/fx-rate", ({ request }) =>
        HttpResponse.json({
          currency: new URL(request.url).searchParams.get("currency") ?? "USD",
          currencies: [],
          current: null,
          max_age_days: 3,
          journal: [],
          journal_available: false,
        }),
      ),
    );
    await openState("admin@demo.example");
    const list = within(await attention());
    const row = (await list.findByText(/Курс USD не обновлялся 3 дн\./)).closest(
      "li",
    ) as HTMLElement;
    expect(row).not.toHaveTextContent("исправляет");
    expect(within(row).getByRole("link", { name: "Открыть «Налоги и валюты»" })).toHaveAttribute(
      "href",
      "/admin/taxes",
    );
  });

  it("готовность не исчезает: шаги, бланк и адрес поддержки; «работает» — только где проверка службы подтверждает", async () => {
    await openState("admin@demo.example");
    const ready = await screen.findByRole("region", { name: /^Готовность · \d+ из \d+$/ });
    const items = await within(ready).findAllByRole("listitem");
    expect(items.length).toBeGreaterThan(5);
    const text = items.map((li) => li.textContent);
    expect(text.some((t) => /Бланк компании/.test(t))).toBe(true);
    expect(text.some((t) => /Адрес поддержки/.test(t))).toBe(true);
    // строки без проверки службы (администратор, компания) — «Готово», а «Работает» не пишут: связи у них нет
    const admin = items.find((li) => /Администратор/.test(li.textContent));
    expect(admin).toHaveTextContent("Готово");
    expect(admin).not.toHaveTextContent("Работает");
    // бланк и адрес поддержки не входят в счёт «N из M» — он тот же, что в «Первом запуске» (Л-08)
    expect(text.find((t) => /Бланк компании/.test(t))).toContain("не входит в счёт");
  });

  it("директор читает состояние: сбои и службы есть; шагов первого запуска и пункта «Каналы и подключения» нет, бланк и адрес поддержки — есть", async () => {
    await openState("director@demo.example");
    expect(await attention()).toBeVisible();
    const ready = await screen.findByRole("region", { name: "Готовность" });
    expect(within(ready).queryByRole("link", { name: "Продолжить настройку" })).toBeNull();
    expect(within(ready).queryByText("Администратор")).toBeNull();
    expect(await within(ready).findByText("Бланк компании")).toBeVisible();
    const menu = screen.getByRole("navigation", { name: "Разделы модуля" });
    expect(within(menu).queryByRole("group", { name: "Каналы и подключения" })).toBeNull();
    expect(within(menu).getByRole("group", { name: "Компания" })).toBeVisible();
  });

  it("строка сбоя службы: у директора нет кнопки на закрытую страницу «Telegram», у администратора есть; заголовок без названия поставщика", async () => {
    const broken = {
      checked_at: "2026-11-23T10:00:00Z",
      cards: [],
      attention: [
        {
          id: "bot:down",
          card: "telegram",
          severity: "fail",
          kind: "service",
          subject: "Ключ OpenAI отклонён",
          detail: null,
          technical: null,
          group: {
            key: "openai",
            headline: "Ключ OpenAI отклонён",
            detail: "Ключ не принят",
            owner: "admin",
            affected: [],
            count: 1,
          },
        },
      ],
    };
    server.use(http.get("*/admin/integrations", () => HttpResponse.json(broken)));
    await openState("director@demo.example");
    const list = within(await attention());
    const row = (await list.findByText("Telegram")).closest("li") as HTMLElement;
    // страница закрыта зрителю: должности не называем, говорим, что делать
    expect(row).toHaveTextContent("передайте тому, кто ведёт настройки");
    expect(row).not.toHaveTextContent("исправляет");
    expect(row).not.toHaveTextContent("OpenAI");
    expect(within(row).queryByRole("link")).toBeNull();
    cleanup();

    server.use(http.get("*/admin/integrations", () => HttpResponse.json(broken)));
    await openState("admin@demo.example");
    const adminRow = (await within(await attention()).findByText("Telegram")).closest(
      "li",
    ) as HTMLElement;
    expect(within(adminRow).getByRole("link", { name: "Открыть «Telegram»" })).toHaveAttribute(
      "href",
      "/admin/telegram",
    );
  });

  it("зоны ничего не направляют — строки «Зон без ответственного … некому взять» в «Требует внимания» нет (Л-10)", async () => {
    server.use(
      http.get("*/admin/responsibility-zones/summary", () =>
        HttpResponse.json({ zones_total: 5, without_responsible: 2, with_problems: 0 }),
      ),
    );
    await openState("admin@demo.example");
    await attention();
    await screen.findByRole("region", { name: "Службы" });
    expect(screen.queryByText(/Зон без ответственного/)).toBeNull();
    expect(screen.queryByText(/некому взять/)).toBeNull();
  });

  it("⚙ из других модулей (`?group=`) ведёт на первую страницу группы, а не на «Состояние»", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin?group=channels");
    expect(await screen.findByRole("heading", { level: 1, name: "Telegram" })).toBeVisible();
  });

  it("сотрудник с одним `company.settings` без `admin` уходит на свою первую страницу", async () => {
    signInAs("accountant@demo.example");
    renderApp("/admin");
    await waitFor(() => {
      expect(screen.queryByRole("heading", { level: 1, name: "Состояние" })).toBeNull();
    });
  });
  // Права, случай C: кнопка проверки службы — тем же ролям, которым отвечает сервер (`admin: full` и `admin.system: full`).
  it("«Проверить» у служб есть при `admin.system: full` и пропадает у роли с `admin: full` без `admin.system`", async () => {
    await openState("admin@demo.example");
    const services = await screen.findByRole("region", { name: "Службы" });
    expect(
      (await within(services).findAllByRole("button", { name: /^Проверить/ })).length,
    ).toBeGreaterThan(0);
    cleanup();
    endSession();

    signInAs("admin@demo.example");
    const session = readSession();
    const admin = session ? buildMe(session) : undefined;
    if (!admin) throw new Error("нет сессии администратора");
    server.use(
      http.get("*/me", () =>
        HttpResponse.json({ ...admin, resources: { ...admin.resources, "admin.system": "read" } }),
      ),
    );
    renderApp("/admin");
    await screen.findByRole("heading", { level: 1, name: "Состояние" });
    const region = await screen.findByRole("region", { name: "Службы" });
    await within(region).findAllByRole("listitem");
    expect(within(region).queryByRole("button", { name: /^Проверить/ })).toBeNull();
  });
});
