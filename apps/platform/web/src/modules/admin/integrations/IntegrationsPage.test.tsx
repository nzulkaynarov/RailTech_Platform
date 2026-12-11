import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { readKb, writeKb } from "../../../mocks/fixtures/kb";
import { overviewWith } from "../../../mocks/statusScenarios";
import { buildMe, readSession } from "../../../mocks/mockSession";
import { server } from "../../../test/server";
import { panelEl, renderAt, signIn, setupIntegrationsTests } from "./testkit";

setupIntegrationsTests();

const KEYS: Record<string, string> = {
  ERP: "erp",
  Telegram: "telegram",
  Почта: "mail",
  "Внешние сервисы": "services",
  "Модели ИИ": "models",
  Расходы: "spend",
  "Хранилище и бэкапы": "storage",
  "Состояние системы": "system",
};

/** Карточка экрана по названию; в боковом окне заголовок может совпадать, поэтому ищем по `data-card`. */
function tile(name: string): HTMLElement {
  const article = document.querySelector<HTMLElement>(`article[data-card="${KEYS[name] ?? name}"]`);
  if (!article) throw new Error(`нет карточки ${name}`);
  return article;
}

const ALERT_LINE = "Оповещения о сбоях сейчас никому не приходят.";

function switchAlertPathsOff(): void {
  const kb = readKb();
  kb.settings["service_alerts"] = {
    telegram_admins: false,
    telegram_channel: "never",
    email_admins: false,
    extra_emails: [],
    repeat_minutes: 60,
  };
  writeKb(kb);
}

describe("Admin · Внешние интеграции: оповещения о сбоях", () => {
  it("оповещения доходят — строки нет", async () => {
    signIn("admin@demo.example");
    renderAt("/admin/integrations");
    await screen.findByRole("heading", { level: 2, name: "Требует внимания" });
    expect(screen.queryByText(ALERT_LINE)).toBeNull();
  });

  it.each([
    ["alerts: null (реестр сервисов недоступен)", null],
    ["поля alerts нет (старый ответ)", undefined],
  ])("%s — строки нет", async (_name, alerts) => {
    const body: Record<string, unknown> = { ...overviewWith() };
    if (alerts === undefined) delete body["alerts"];
    else body["alerts"] = alerts;
    server.use(http.get("*/admin/integrations", () => HttpResponse.json(body)));
    signIn("admin@demo.example");
    renderAt("/admin/integrations");
    await screen.findByRole("heading", { level: 2, name: "Сервисы" });
    expect(screen.queryByText(ALERT_LINE)).toBeNull();
  });

  it("оповещения никому не приходят — одна строка над карточками со ссылкой «Настроить» на блок настроек", async () => {
    switchAlertPathsOff();
    signIn("admin@demo.example");
    renderAt("/admin/integrations");
    const line = await screen.findByText(ALERT_LINE);
    expect(screen.getAllByText(ALERT_LINE)).toHaveLength(1);
    const cards = screen.getByRole("heading", { level: 2, name: "Сервисы" });
    expect(line.compareDocumentPosition(cards) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("link", { name: "Настроить" })).toHaveAttribute(
      "href",
      "/admin/notifications#pf-bot-section-service_alerts",
    );
  });
});

describe("Admin · Внешние интеграции: обзор", () => {
  it("администратор: восемь карточек, под ними «Требует внимания», у каждой статус словом и последняя проверка", async () => {
    signIn("admin@demo.example");
    renderAt("/admin/integrations");

    expect(await screen.findByRole("heading", { level: 1, name: "Сервисы" })).toBeVisible();
    const attention = await screen.findByRole("heading", { level: 2, name: "Требует внимания" });
    // Карточки настроек стоят раньше «Требует внимания» (S3): первый экран — то, что настраивают
    const cards = screen.getByRole("heading", { level: 2, name: "Сервисы" });
    expect(
      cards.compareDocumentPosition(attention) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    const titles = screen
      .getAllByRole("heading", { level: 3 })
      .map((h) => h.textContent)
      .filter((text) =>
        [
          "ERP",
          "Telegram",
          "Почта",
          "Внешние сервисы",
          "Модели ИИ",
          "Расходы",
          "Хранилище и бэкапы",
          "Состояние системы",
        ].includes(text),
      );
    expect(titles).toEqual([
      "ERP",
      "Telegram",
      "Почта",
      "Внешние сервисы",
      "Модели ИИ",
      "Расходы",
      "Хранилище и бэкапы",
      "Состояние системы",
    ]);

    // Статус пятью уровнями — всегда словом.
    expect(within(tile("ERP")).getByText("Работает")).toBeVisible();
    expect(within(tile("Почта")).getByText("Внимание")).toBeVisible();
    expect(within(tile("Модели ИИ")).getByText("Сбой")).toBeVisible();
    expect(within(tile("Внешние сервисы")).getByText("Сбой")).toBeVisible();
    // подпись равна проверенному: «Модели ИИ» — шлюз и ключи, не бюджет (Л-02)
    expect(within(tile("Модели ИИ")).getByText(/шлюз и ключи моделей, не бюджет/)).toBeVisible();
    expect(within(tile("Состояние системы")).getByText("Внимание")).toBeVisible();
    for (const name of ["ERP", "Telegram", "Почта", "Хранилище и бэкапы"]) {
      expect(within(tile(name)).getByText(/проверено .*назад|проверено только что/)).toBeVisible();
    }
    expect(within(tile("Расходы")).getByText(/Расход сегодня: 1,60 USD/)).toBeVisible();
    // Администратору доступны «Проверить» на карточках и нет подписи «Только просмотр».
    expect(within(tile("ERP")).getByRole("button", { name: "Проверить: ERP" })).toBeEnabled();
    expect(screen.queryByText("Только просмотр")).not.toBeInTheDocument();
  });

  it("пунктов «Скоро» нет: экран показывает только подключённое и то, что можно подключить (СЦ-3)", async () => {
    signIn("admin@demo.example");
    renderAt("/admin/integrations");
    expect(await screen.findByRole("heading", { level: 1 })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Следующие подключения" })).toBeNull();
    expect(screen.queryByText("Скоро")).toBeNull();
  });

  it("«Требует внимания»: сначала сбои, затем предупреждения; одна причина — одна строка с «с …», «Кто исправляет» и действием", async () => {
    signIn("admin@demo.example");
    renderAt("/admin/integrations");

    const section = (
      await screen.findByRole("heading", { level: 2, name: "Требует внимания" })
    ).closest("section");
    if (!section) throw new Error("нет раздела");
    const rows = within(section).getAllByRole("listitem");
    const severities = rows.map((row) => row.getAttribute("data-severity"));
    expect(severities).toEqual([...severities].sort((a, b) => order(a) - order(b)));
    expect(severities[0]).toBe("fail");

    // OpenAI: строка вендора и две роли моделей — одна строка, а не три
    const openai = rows.filter((row) => within(row).queryByText(/Ключ OpenAI отклонён/));
    expect(openai).toHaveLength(1);
    const row = openai[0] as HTMLElement;
    expect(within(row).getByText("Сломано")).toBeVisible();
    expect(
      within(row).getByText(/не работают: поиск по базе знаний, проверка качества ответов/),
    ).toBeVisible();
    expect(within(row).getByText(/^с 26\.10\.2026/)).toBeVisible();
    expect(
      within(row).getByText("ключ и оплата — у владельца компании", { exact: false }),
    ).toBeVisible();
    // одно главное действие по смыслу и запасные
    expect(
      within(row).getByRole("button", { name: "Ввести новый ключ: Ключ OpenAI отклонён" }),
    ).toBeVisible();
    expect(within(row).getByRole("button", { name: /Написать владельцу/ })).toBeVisible();
    expect(within(row).getByRole("button", { name: /Выключить провайдера/ })).toBeVisible();
    // роли моделей отдельными строками не повторяются
    expect(within(section).queryByText("Поиск по базе знаний", { selector: "span" })).toBeNull();
    expect(within(section).queryByText(/401: ключ отклонён провайдером/)).not.toBeInTheDocument();

    const mail = rows.find((r) => within(r).queryByText("В очереди 3 письма дольше 15 минут"));
    expect(within(mail as HTMLElement).getByText("Работает с перебоями")).toBeVisible();
    // «Ожидаемо на стенде» (docling) и «Выключено намеренно» (СМС) в «Требует внимания» не попадают
    expect(within(section).queryByText(/Распознавание документов недоступно/)).toBeNull();
    expect(within(section).queryByText(/СМС-уведомления/)).toBeNull();
  });

  it("клик по карточке открывает её в боковом окне (?card=)", async () => {
    signIn("admin@demo.example");
    const { router } = renderAt("/admin/integrations");
    await screen.findByRole("heading", { level: 2, name: "Сервисы" });

    fireEvent.click(within(tile("Модели ИИ")).getByRole("link", { name: "Открыть: Модели ИИ" }));

    expect(
      await within(await panelEl()).findByRole("heading", { level: 3, name: "Модели ИИ" }),
    ).toBeVisible();
    expect(router.state.location.search).toContain("card=models");
    expect(tile("Модели ИИ")).toHaveAttribute("data-selected", "true");
  });

  it("«Проверить» на карточке «Почта»: итог словами, сервис восстановлен — строка уходит из «Требует внимания»", async () => {
    signIn("admin@demo.example");
    renderAt("/admin/integrations");
    expect(await screen.findByText("В очереди 3 письма дольше 15 минут")).toBeVisible();

    fireEvent.click(within(tile("Почта")).getByRole("button", { name: "Проверить: Почта" }));

    expect(await within(tile("Почта")).findByText("Проверено: Работает")).toBeVisible();
    await waitFor(() => {
      expect(within(tile("Почта")).getByText("Работает", { selector: "span" })).toBeVisible();
    });
    expect(screen.queryByText("В очереди 3 письма дольше 15 минут")).not.toBeInTheDocument();
  });

  it("сбой проверки показан словами в карточке, а не молчанием", async () => {
    signIn("admin@demo.example");
    server.use(
      http.post("*/admin/integrations/erp/check", () =>
        HttpResponse.json(
          {
            code: "INTEGRATION_FAILED",
            message: "x",
            source: "crm",
            details: { reason: "erp_unavailable" },
          },
          { status: 502 },
        ),
      ),
    );
    renderAt("/admin/integrations");
    await screen.findByRole("heading", { level: 2, name: "Сервисы" });

    fireEvent.click(within(tile("ERP")).getByRole("button", { name: "Проверить: ERP" }));

    expect(await within(tile("ERP")).findByRole("alert")).toHaveTextContent("ERP не отвечает.");
  });

  it("директор: «Сервисы» — страница фундамента, ему «Нет доступа» (ЕВ-2а); BFF на изменение отвечает 403 и без интерфейса", async () => {
    signIn("director@demo.example");
    renderAt("/admin/integrations?card=erp&panel=open");

    expect(await screen.findByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    expect(screen.queryByRole("heading", { level: 1, name: "Сервисы" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Проверить/ })).not.toBeInTheDocument();
    const response = await fetch("/api/v1/admin/integrations/erp/check", {
      method: "POST",
      headers: { "X-CSRF-Token": "mock-csrf-token-0123456789abcdef" },
    });
    expect(response.status).toBe(403);
  });

  it("роль с «admin: full», но без «admin.system: full» видит страницу без кнопок изменения (как отвечает сервер)", async () => {
    signIn("admin@demo.example");
    const session = readSession();
    const admin = session ? buildMe(session) : undefined;
    if (!admin) throw new Error("нет сессии администратора");
    server.use(
      http.get("*/me", () =>
        HttpResponse.json({ ...admin, resources: { ...admin.resources, "admin.system": "read" } }),
      ),
    );
    renderAt("/admin/integrations");

    expect(await screen.findByRole("heading", { level: 1, name: "Сервисы" })).toBeVisible();
    await screen.findByRole("heading", { level: 2, name: "Требует внимания" });
    // BFF меняет только при `admin: full` и `admin.system: full` вместе: ни «Проверить», ни «Проверить снова», ни форм ключа
    expect(screen.queryByRole("button", { name: /^Проверить/ })).not.toBeInTheDocument();
  });

  it("администратор читает расходы", async () => {
    signIn("admin@demo.example");
    // Расходы — своя страница «Каналы и подключения · ИИ» (SET-IA, ЕВ-2а); старый адрес карточки уводит туда
    renderAt("/admin/integrations?card=spend&panel=open");
    await screen.findByRole("heading", { level: 1, name: "ИИ" });
    const side = document.getElementById("main-content") as HTMLElement;
    expect(
      await within(side).findByRole("heading", { level: 4, name: "Расходы бота" }),
    ).toBeVisible();
    expect(await within(side).findByRole("table", { name: "Провайдеры за сегодня" })).toBeVisible();
    expect(
      await within(side).findByRole("heading", { level: 4, name: "Вся система" }),
    ).toBeVisible();
    expect(await within(side).findByRole("table", { name: "Расходы по группам" })).toBeVisible();
  });

  it("CRM отказала в части данных: карточка помечена, остальные работают, в панели — «Недоступно вашей роли»", async () => {
    signIn("admin@demo.example");
    server.use(
      http.get("*/admin/integrations/models", () =>
        HttpResponse.json({ code: "FORBIDDEN", message: "x", source: "crm" }, { status: 403 }),
      ),
    );
    renderAt("/admin/integrations?card=models&panel=open");

    expect(await within(await panelEl()).findByText("Недоступно вашей роли")).toBeVisible();
    expect(await screen.findByRole("heading", { level: 2, name: "Сервисы" })).toBeVisible();
  });

  it("слово «Не удалось проверить» не стоит рядом со строкой «Всё в порядке» (W15-G-6, Л-27)", async () => {
    signIn("admin@demo.example");
    const original = await fetch("/api/v1/admin/integrations").then(
      (r) => r.json() as Promise<{ cards: Record<string, unknown>[] }>,
    );
    server.use(
      http.get("*/admin/integrations", () =>
        HttpResponse.json({
          ...original,
          cards: original.cards.map((c) =>
            c["key"] === "models"
              ? {
                  ...c,
                  status: "unknown",
                  note: "all_ok",
                  fact: { state: "unknown", checked_at: null, source: "none", live: false },
                }
              : c,
          ),
        }),
      ),
    );
    renderAt("/admin/integrations");

    const models = await waitFor(() => tile("Модели ИИ"));
    expect(
      within(models).getByText("Не удалось проверить", { selector: ".ant-tag" }),
    ).toBeVisible();
    expect(within(models).queryByText("Всё в порядке")).toBeNull();
    expect(within(models).queryByText("Работает")).toBeNull();
  });

  it("пустой «Требует внимания» не говорит «Всё в порядке», пока есть непроверенное или устаревшее", async () => {
    signIn("admin@demo.example");
    const stale = { state: "stale", checked_at: null, source: "check", live: false };
    server.use(
      http.get("*/admin/integrations", async () => {
        const { overviewWith } = await import("../../../mocks/statusScenarios");
        return HttpResponse.json(
          overviewWith({
            mail: stale as never,
            telegram: { ...stale, state: "not_verified" } as never,
          }),
        );
      }),
    );
    renderAt("/admin/integrations");

    expect(
      await screen.findByText(/Проблем не найдено, но не всё проверено: Telegram, Почта/),
    ).toBeVisible();
    expect(screen.queryByText(/Всё в порядке: сбоев/)).toBeNull();
  });

  it("ERP: сбой сервиса при живой связи подписан его названием, а не «связь с расчётами»", async () => {
    signIn("admin@demo.example");
    const broken = { state: "broken", checked_at: null, source: "check", live: true };
    server.use(
      http.get("*/admin/integrations", async () => {
        const { overviewWith } = await import("../../../mocks/statusScenarios");
        const body = overviewWith({ erp: broken as never });
        return HttpResponse.json({
          ...body,
          cards: body.cards.map((card) =>
            card.key === "erp" ? { ...card, scope_label: "Справочник ТН ВЭД" } : card,
          ),
        });
      }),
    );
    renderAt("/admin/integrations");

    await screen.findByRole("heading", { level: 2, name: "Требует внимания" });
    const erp = tile("ERP");
    expect(within(erp).getByText(/Справочник ТН ВЭД/)).toBeVisible();
    expect(within(erp).queryByText(/связь с расчётами/)).toBeNull();
  });

  it("пустой «Требует внимания» при свежих проверках — «Всё в порядке»", async () => {
    signIn("admin@demo.example");
    server.use(
      http.get("*/admin/integrations", async () => {
        const { overviewWith } = await import("../../../mocks/statusScenarios");
        return HttpResponse.json(overviewWith());
      }),
    );
    renderAt("/admin/integrations");

    expect(
      await screen.findByText(/Всё в порядке: сбоев и неподключённых сервисов нет/),
    ).toBeVisible();
  });

  it("Раздел «Контакты» не ответил целиком: понятный текст и «Повторить»", async () => {
    signIn("admin@demo.example");
    server.use(
      http.get("*/admin/integrations", () =>
        HttpResponse.json(
          { code: "BACKEND_UNAVAILABLE", message: "x", source: "crm" },
          { status: 503 },
        ),
      ),
    );
    renderAt("/admin/integrations");

    expect(await screen.findByText("Не удалось загрузить интеграции")).toBeVisible();
    expect(screen.getByRole("button", { name: "Повторить" })).toBeVisible();
  });
});

describe("Admin · Внешние интеграции: доступ", () => {
  it("без раздела admin пункта нет в меню, а по прямому адресу — «Нет доступа»", async () => {
    signIn("manager@demo.example");
    renderAt("/admin/integrations");

    expect(await screen.findByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    expect(screen.queryByRole("link", { name: "Настройки" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Подключения" })).not.toBeInTheDocument();
  });

  it("у администратора пункт «Внешние интеграции» в подменю Admin", async () => {
    signIn("admin@demo.example");
    renderAt("/admin/integrations");

    const menu = await screen.findByRole("navigation", { name: "Разделы модуля" });
    // все страницы видны сразу, текущая — подсвечена
    expect(within(menu).getByRole("group", { name: "Каналы и подключения" })).toBeVisible();
    expect(within(menu).getByRole("link", { name: "Сервисы" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });
});

function order(severity: string | null): number {
  return severity === "fail" ? 0 : severity === "warn" ? 1 : 2;
}
