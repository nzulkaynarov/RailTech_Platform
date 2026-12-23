import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { HttpResponse, http } from "msw";
import { readKb } from "../../../mocks/fixtures/kb";
import { overviewWith } from "../../../mocks/statusScenarios";
import { server } from "../../../test/server";
import { panelEl, renderAt, setupBotTests, signIn } from "../../../test/botKit";
// Раздел грузится лениво (`router`): без этой строки первый тест файла оплачивает преобразование и импорт всего раздела
// внутри своего ожидания в 5 с и краснеет на нагруженной машине. Здесь это время фазы импорта, а не проверки.
import "..";

setupBotTests();

/**
 * Разделы бывшего «Telegram-бота» после SET-IA — на страницах своих групп Настроек: Каналы связи · Telegram (вкладки
 * «Подключение · Группы с клиентами · Тексты · Поведение · Шаблоны ответов · База знаний»), Время и сроки, Уведомления, Формы сайта, Справочники
 * (причины отказа), Реквизиты и бланк (контакты для клиентов), ИИ (дневной лимит), Выгрузки.
 */
async function openPage(email: string, path: string, title: string) {
  signIn(email);
  const view = renderAt(path);
  expect(await screen.findByRole("heading", { level: 1, name: title })).toBeVisible();
  return view;
}

const openTelegram = (email: string, search = "") =>
  openPage(email, `/admin/telegram${search}`, "Telegram");

function tab(name: string) {
  fireEvent.click(
    within(screen.getByRole("tablist", { name: "Разделы Telegram-бота" })).getByRole("tab", {
      name,
    }),
  );
}

/** Форма раздела бота на странице — область с заголовком раздела. */
async function form(name: string) {
  return screen.findByRole("region", { name });
}

describe("Настройки · Telegram и разделы бота по группам (SET-IA)", () => {
  it("Telegram: один уровень вкладок «Подключение · Группы с клиентами · Тексты · Поведение · Шаблоны ответов · База знаний»", async () => {
    await openTelegram("admin@demo.example");
    const tabs = screen.getByRole("tablist", { name: "Разделы Telegram-бота" });
    expect(
      within(tabs)
        .getAllByRole("tab")
        .map((t) => t.textContent),
    ).toEqual([
      "Подключение",
      "Группы с клиентами",
      "Тексты",
      "Поведение",
      "Шаблоны ответов",
      "База знаний",
    ]);
    expect(within(tabs).getByRole("tab", { name: "Подключение" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(await screen.findByText("@demo_railtech_bot")).toBeVisible();
    expect(screen.getByRole("button", { name: "Сменить токен" })).toBeVisible();
    // без вложенной навигации разделов внутри вкладки
    expect(screen.queryByRole("navigation", { name: "Разделы настроек бота" })).toBeNull();

    tab("База знаний");
    expect(await screen.findByRole("link", { name: "Открыть базу знаний" })).toHaveAttribute(
      "href",
      "/crm/kb",
    );
    expect(await screen.findByText("Минимальное сходство, чтобы бот отвечал (0–1)")).toBeVisible();
  });

  it("«Поведение»: поведение бота, квалификация, стоп-слова и конкуренты — формами одна под другой", async () => {
    await openTelegram("admin@demo.example", "?tab=behavior");
    const expectations: Record<string, string> = {
      "Поведение бота": "Максимум слов в ответе",
      Квалификация: "Обязательные факты",
      "Стоп-слова": "Слова",
      Конкуренты: "Слова",
    };
    for (const [name, label] of Object.entries(expectations)) {
      expect(await within(await form(name)).findAllByText(label)).not.toHaveLength(0);
    }
    // Пороги передачи лида менеджеру — поведение бота (ЕВ-2а, стр. 10): здесь, а срок ответа — на «Времени и сроках»
    const handoff = await form("Правила передачи");
    expect(await within(handoff).findAllByText("Оценка лида для передачи")).not.toHaveLength(0);
    expect(within(handoff).queryByLabelText("Время на ответ")).toBeNull();
    expect(within(handoff).queryByLabelText("Повторное напоминание через")).toBeNull();
    // Разделы других групп сюда не попали; переключатель ИИ — на странице «ИИ»
    expect(screen.queryByRole("region", { name: "Валюта сделок" })).toBeNull();
    expect(screen.queryByText(/ИИ-помощь менеджеру при ответе/)).toBeNull();
    // Подпись письма правится только в «Шаблоны → Подпись»: сырой формы раздела здесь нет
    expect(screen.queryByRole("region", { name: /mail_signature|Подпись/ })).toBeNull();
    expect(screen.queryByText(/mail_signature|company_rows/)).toBeNull();
  });

  // По тесту на страницу: восемь открытий подряд в одном тесте под полной нагрузкой не укладывались в 20 с.
  const BOT_PAGES: [string, string, string, string][] = [
    ["/admin/timing", "Время и сроки", "Рабочие часы", "Начало рабочего дня"],
    ["/admin/timing", "Время и сроки", "Срок первого ответа и напоминание", "Время на ответ"],
    ["/admin/notifications", "Уведомления", "Оповещения команды", "Дежурные"],
    [
      "/admin/notifications",
      "Уведомления",
      "Оповещения о сбоях сервисов",
      "Личное сообщение админам в Telegram",
    ],
    [
      "/admin/web-forms",
      "Формы сайта",
      "Форма «Заявка» с сайта",
      "Минимальное время заполнения формы",
    ],
    [
      "/admin/dictionaries?list=deals",
      "Справочники",
      "Валюта сделок",
      "Валюта по умолчанию (код ISO, например UZS)",
    ],
    ["/admin/ai-spend", "ИИ", "Бюджет моделей", "Дневной бюджет"],
    [
      "/admin/ai-spend",
      "ИИ",
      "ИИ-помощь менеджеру",
      "ИИ-помощь менеджеру при ответе («Черновик», «Улучшить»)",
    ],
    [
      "/admin/company",
      "Реквизиты и бланк",
      "Адреса для ссылок команды",
      "Адрес для ссылок в канале команды",
    ],
  ];
  it.each(BOT_PAGES)(
    "раздел бота на странице своей группы и подписан на языке сотрудника: %s · %s",
    async (path, title, section, label) => {
      const { router } = await openPage("admin@demo.example", path, title);
      expect(await within(await form(section)).findAllByText(label)).not.toHaveLength(0);
      router.dispose();
    },
  );

  it("срок первого ответа лиду — оба поля (Telegram и сайт) на «Времени и сроках», а порогов передачи там нет (ЕВ-2а, стр. 7 и 10)", async () => {
    await openPage("admin@demo.example", "/admin/timing", "Время и сроки");
    const telegram = await form("Срок первого ответа и напоминание");
    expect(await within(telegram).findByLabelText("Время на ответ")).toBeVisible();
    const site = await form("Срок первого ответа на заявку с сайта");
    expect(await within(site).findByLabelText("Время на первый ответ с сайта")).toBeVisible();
    expect(screen.queryByLabelText("Оценка лида для передачи")).toBeNull();
    expect(screen.queryByRole("region", { name: "Правила передачи" })).toBeNull();
  });

  it("«Формы сайта»: антиспам остаётся, срока ответа здесь нет — он на «Времени и сроках»", async () => {
    await openPage("admin@demo.example", "/admin/web-forms", "Формы сайта");
    const spam = await form("Форма «Заявка» с сайта");
    expect(await within(spam).findByLabelText("Минимальное время заполнения формы")).toBeVisible();
    expect(within(spam).queryByLabelText("Время на первый ответ с сайта")).toBeNull();
  });

  it("срок первого ответа с сайта сохраняется вместе с остальными полями раздела: чужие значения не теряются", async () => {
    await openPage("admin@demo.example", "/admin/timing", "Время и сроки");
    const site = await form("Срок первого ответа на заявку с сайта");
    const field = await within(site).findByLabelText("Время на первый ответ с сайта");
    fireEvent.change(field, { target: { value: "30" } });
    fireEvent.click(await within(site).findByRole("button", { name: /Сохранить/ }));
    expect(
      await screen.findByText("Настройки «Срок первого ответа на заявку с сайта» сохранены"),
    ).toBeVisible();
    // антиспам-поля раздела не показаны на этой странице, но в теле сохранения остались как были
    expect(readKb().settings["web_form"]).toMatchObject({
      first_response_sla_minutes: 30,
      min_fill_seconds: 3,
      token_ttl_minutes: 60,
    });
  });

  it("канал команды выбирается в «Telegram · Подключение» — ссылка туда из «Уведомлений»", async () => {
    await openPage("admin@demo.example", "/admin/notifications", "Уведомления");
    const channel = await form("Оповещения команды");
    expect(within(channel).queryByLabelText("ID приватного канала")).toBeNull();
    expect(within(channel).getByRole("link", { name: "Открыть «Telegram»" })).toHaveAttribute(
      "href",
      "/admin/telegram",
    );
  });

  it("«Оповещения о сбоях сервисов»: устаревшего поля нет; когда выключены все пути (и не сохранено) — предупреждение, сохранять можно", async () => {
    await openPage("admin@demo.example", "/admin/notifications", "Уведомления");
    const block = await form("Оповещения о сбоях сервисов");
    expect(within(block).queryByText(/Не чаще одного оповещения/)).toBeNull();
    expect(block.querySelector("#bot-service_alerts_repeat_minutes")).toBeNull();
    expect(within(block).queryByText(/Оповещения о сбоях сейчас никому не приходят/)).toBeNull();

    fireEvent.click(
      within(block).getByRole("switch", { name: "Личное сообщение админам в Telegram" }),
    );
    fireEvent.click(within(block).getByRole("switch", { name: "Письмо админам на почту" }));
    fireEvent.mouseDown(within(block).getByRole("combobox", { name: "Сообщение в канал команды" }));
    fireEvent.click(await screen.findByText("Никогда"));
    expect(
      await within(block).findByText("Оповещения о сбоях сейчас никому не приходят."),
    ).toBeVisible();
    expect(within(block).queryByRole("link", { name: "Настроить" })).toBeNull();
    expect(within(block).getByRole("button", { name: /Сохранить/ })).toBeEnabled();

    // скрытое поле не теряется при сохранении
    fireEvent.click(within(block).getByRole("button", { name: /Сохранить/ }));
    await waitFor(() => {
      expect(readKb().settings["service_alerts"]).toMatchObject({ repeat_minutes: 60 });
    });
  });

  describe("«Оповещения о сбоях сервисов»: предупреждение по ответу CRM", () => {
    const LINE = "Оповещения о сбоях сейчас никому не приходят.";

    function overviewAlerts(alerts: unknown) {
      server.use(
        http.get("*/admin/integrations", () => HttpResponse.json({ ...overviewWith(), alerts })),
      );
    }

    it("пути включены, адресатов нет (`no_recipients`) и раздел не менялся — строка есть; правка раздела отдаёт решение форме", async () => {
      overviewAlerts({ reachable: false, reason: "no_recipients" });
      await openPage("admin@demo.example", "/admin/notifications", "Уведомления");
      const block = await form("Оповещения о сбоях сервисов");
      expect(await within(block).findByText(LINE)).toBeVisible();

      fireEvent.click(within(block).getByRole("switch", { name: "Письмо админам на почту" }));
      await waitFor(() => {
        expect(within(block).queryByText(LINE)).toBeNull();
      });
    });

    it.each([
      ["alerts: null", null],
      ["достижимо", { reachable: true, reason: null }],
      ["`no_paths` от CRM при включённых путях формы", { reachable: false, reason: "no_paths" }],
    ])("%s — строки нет", async (_name, alerts) => {
      overviewAlerts(alerts);
      await openPage("admin@demo.example", "/admin/notifications", "Уведомления");
      const block = await form("Оповещения о сбоях сервисов");
      await within(block).findByRole("switch", { name: "Письмо админам на почту" });
      await new Promise((resolve) => setTimeout(resolve, 100));
      expect(within(block).queryByText(LINE)).toBeNull();
    });

    it("ответ обзора с ошибкой — строки нет", async () => {
      server.use(http.get("*/admin/integrations", () => new HttpResponse(null, { status: 503 })));
      await openPage("admin@demo.example", "/admin/notifications", "Уведомления");
      const block = await form("Оповещения о сбоях сервисов");
      await within(block).findByRole("switch", { name: "Письмо админам на почту" });
      await new Promise((resolve) => setTimeout(resolve, 100));
      expect(within(block).queryByText(LINE)).toBeNull();
    });
  });

  it("сохранение раздела: «Есть несохранённые изменения», сообщение; «Отменить изменения» возвращает значения", async () => {
    await openPage("admin@demo.example", "/admin/company", "Реквизиты и бланк");
    const contacts = await form("Адреса для ссылок команды");
    // Адрес кабинета клиента правится только в «Сервисах» (ЕВ-2а, стр. 3): здесь его нет;
    // название, телефон, сайт и адрес компании ведёт ERP (MAIL-SIG-1): полей нет
    expect(within(contacts).queryByLabelText(/Адрес кабинета/)).toBeNull();
    for (const gone of [
      "Название компании",
      "Сайт компании",
      "Адрес компании",
      /Телефон компании/,
    ]) {
      expect(within(contacts).queryByLabelText(gone)).toBeNull();
    }
    const name = await within(contacts).findByLabelText("Адрес для ссылок в канале команды");

    fireEvent.change(name, { target: { value: "https://crm.group.example" } });
    await waitFor(() => {
      expect(within(contacts).getByRole("status")).toHaveTextContent(
        "Есть несохранённые изменения",
      );
    });
    fireEvent.click(within(contacts).getByRole("button", { name: "Отменить изменения" }));
    await waitFor(() => {
      expect(within(contacts).getByLabelText("Адрес для ссылок в канале команды")).toHaveValue(
        "https://crm.demo.railtech.example",
      );
    });

    fireEvent.change(within(contacts).getByLabelText("Адрес для ссылок в канале команды"), {
      target: { value: "https://crm.group.example" },
    });
    fireEvent.click(within(contacts).getByRole("button", { name: /Сохранить/ }));
    expect(
      await screen.findByText("Настройки «Адреса для ссылок команды» сохранены"),
    ).toBeVisible();
    // Сохранение настройки — без «Что произойдёт» (CONVENTIONS §2 п. 8, S1)
    expect(within(contacts).queryByRole("group", { name: "Что произойдёт" })).toBeNull();
  });

  it("CRM не принимает значение: путь поля из ответа подсвечивает поле, сохранить после исправления можно", async () => {
    await openPage("admin@demo.example", "/admin/company", "Реквизиты и бланк");
    const contacts = await form("Адреса для ссылок команды");
    fireEvent.change(await within(contacts).findByLabelText("Адрес для ссылок в канале команды"), {
      target: { value: "javascript:alert(1)" },
    });
    fireEvent.click(within(contacts).getByRole("button", { name: /Сохранить/ }));
    expect(
      await within(contacts).findByText("Значения не приняты: проверьте отмеченные поля."),
    ).toBeVisible();
    fireEvent.change(within(contacts).getByLabelText("Адрес для ссылок в канале команды"), {
      target: { value: "https://crm.profili.example" },
    });
    fireEvent.click(await within(contacts).findByRole("button", { name: /Сохранить/ }));
    expect(
      await screen.findByText("Настройки «Адреса для ссылок команды» сохранены"),
    ).toBeVisible();
  });

  it("рабочие часы: время, дни недели, праздники и часовой пояс — типизированные поля", async () => {
    await openPage("admin@demo.example", "/admin/timing", "Время и сроки");
    const hours = await form("Рабочие часы");
    expect(await within(hours).findByLabelText("Начало рабочего дня")).toHaveValue("09:00");
    expect(within(hours).getByLabelText("Конец рабочего дня")).toHaveValue("18:00");
    const days = within(hours).getByRole("group", { name: /Рабочие дни/ });
    expect(within(days).getByRole("checkbox", { name: "Пн" })).toBeChecked();
    expect(within(days).getByRole("checkbox", { name: "Сб" })).not.toBeChecked();
    fireEvent.click(within(days).getByRole("checkbox", { name: "Сб" }));
    await waitFor(() => {
      expect(within(hours).getByRole("status")).toHaveTextContent("Есть несохранённые изменения");
    });
    fireEvent.click(within(hours).getByRole("button", { name: /Сохранить/ }));
    expect(await screen.findByText("Настройки «Рабочие часы» сохранены")).toBeVisible();
  });

  it("правила передачи: пробный прогон считает на значениях из формы и ничего не сохраняет", async () => {
    await openTelegram("admin@demo.example", "?tab=behavior");
    await form("Правила передачи");
    const dry = await screen.findByRole("region", { name: "Пробный прогон правил передачи" });
    fireEvent.click(
      within(dry).getByRole("button", { name: /Проверить на последних 50 диалогах/ }),
    );
    const first = await within(dry).findByRole("status", { name: "Итог пробного прогона" });
    expect(within(first).getByText("Передач сейчас").nextSibling).toHaveTextContent("12");
    expect(within(first).getByText("Передач с новыми правилами").nextSibling).toHaveTextContent(
      "12",
    );
    expect(within(first).getByText(/Изменится: 0/)).toBeVisible();

    fireEvent.change(screen.getByLabelText("Оценка лида для передачи"), {
      target: { value: "55" },
    });
    fireEvent.click(
      await within(dry).findByRole("button", { name: /Проверить на последних 50 диалогах/ }),
    );
    await waitFor(() => {
      const result = within(dry).getByRole("status", { name: "Итог пробного прогона" });
      expect(within(result).getByText("Передач с новыми правилами").nextSibling).toHaveTextContent(
        "15",
      );
    });
    expect(within(dry).getByText(/Изменится у лидов: 2/)).toBeVisible();
    expect(
      within(await form("Правила передачи"))
        .getAllByRole("status")
        .map((el) => el.textContent),
    ).toContain("Есть несохранённые изменения");
  });

  it("несохранённые изменения: уход со страницы спрашивает «Выйти без сохранения?», «Остаться» оставляет форму", async () => {
    await openPage("admin@demo.example", "/admin/timing", "Время и сроки");
    const hours = await form("Рабочие часы");
    fireEvent.click(
      within(await within(hours).findByRole("group", { name: /Рабочие дни/ })).getByRole(
        "checkbox",
        { name: "Сб" },
      ),
    );
    const menu = screen.getByRole("navigation", { name: "Разделы модуля" });
    fireEvent.click(within(menu).getByRole("link", { name: "История" }));
    expect(
      await screen.findByRole("dialog", { name: "Выйти без сохранения?" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Остаться" }));
    expect(within(hours).getByRole("status")).toHaveTextContent("Есть несохранённые изменения");

    fireEvent.click(within(menu).getByRole("link", { name: "История" }));
    const leave = await screen.findAllByRole("button", { name: "Выйти без сохранения" });
    fireEvent.click(leave[leave.length - 1] as HTMLElement);
    expect(await screen.findByRole("heading", { level: 1, name: "История" })).toBeVisible();
  });
});

describe("Настройки · Telegram: тексты", () => {
  it("группы с таблицей «название · ru · uz · en», поиск по названию и по ситуации", async () => {
    await openTelegram("admin@demo.example", "?tab=texts");

    expect(await screen.findByRole("heading", { level: 2, name: "Тексты бота" })).toBeVisible();
    expect(await screen.findByText(/Приветствие и согласие · /)).toBeVisible();
    expect(screen.getByRole("columnheader", { name: "Русский" })).toBeVisible();
    expect(screen.getByText("Приветствие")).toBeVisible();

    fireEvent.change(
      screen.getByRole("searchbox", { name: "Найти текст по названию или ситуации" }),
      {
        target: { value: "нерабочее" },
      },
    );
    expect(await screen.findByText("Передача менеджеру (нерабочее время)")).toBeInTheDocument();
    expect(screen.queryByText("Приветствие")).toBeNull();
    fireEvent.change(
      screen.getByRole("searchbox", { name: "Найти текст по названию или ситуации" }),
      {
        target: { value: "ничего-такого" },
      },
    );
    expect(await screen.findByText("Ничего не найдено: измените запрос.")).toBeVisible();
  });

  it("правка текста в боковом окне: три языка, предпросмотр подстановок, без «Что произойдёт», сохранение раздела", async () => {
    await openTelegram("admin@demo.example", "?tab=texts");

    fireEvent.click(await screen.findByRole("button", { name: "Приветствие" }));
    const panel = await panelEl();
    expect(
      await within(panel).findByRole("heading", { level: 3, name: "Приветствие" }),
    ).toBeVisible();
    expect(within(panel).queryByRole("group", { name: "Что произойдёт" })).toBeNull();
    const ru = within(panel).getByLabelText("Приветствие · Русский");
    fireEvent.change(ru, { target: { value: "Здравствуйте! Вас приветствует {company}." } });
    expect(
      await within(panel).findByText(
        /Предпросмотр: Здравствуйте! Вас приветствует RailTech \(демо\)\./,
      ),
    ).toBeVisible();
    fireEvent.click(within(panel).getByRole("button", { name: "Сохранить раздел" }));
    expect(await screen.findByText("Настройки «Тексты бота» сохранены")).toBeVisible();
  });

  it("пустой перевод: CRM называет путь, панель открывается на нём, исправление сохраняется", async () => {
    await openTelegram("admin@demo.example", "?tab=texts");

    fireEvent.click(await screen.findByRole("button", { name: "Приветствие" }));
    const panel = await panelEl();
    fireEvent.change(await within(panel).findByLabelText("Приветствие · Узбекский"), {
      target: { value: "" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Сохранить раздел" }));

    expect(await within(panel).findAllByText("Нет перевода")).not.toHaveLength(0);
    fireEvent.change(within(panel).getByLabelText("Приветствие · Узбекский"), {
      target: { value: "Salom!" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Сохранить раздел" }));
    expect(await screen.findByText("Настройки «Тексты бота» сохранены")).toBeVisible();
  });
});

describe("Настройки · Telegram: шаблоны ответов", () => {
  it("список, создание без «Что произойдёт», правка и удаление (удаление — с ним)", async () => {
    await openTelegram("admin@demo.example", "?tab=templates");

    expect(await screen.findByRole("heading", { level: 2, name: "Шаблоны ответов" })).toBeVisible();
    expect(
      await screen.findByRole("link", { name: "Открыть шаблон: Пришлю КП сегодня" }),
    ).toBeVisible();

    fireEvent.click(screen.getByRole("link", { name: "Новый шаблон" }));
    let panel = await panelEl();
    const form = await within(panel).findByRole("form", { name: "Новый шаблон" });
    expect(within(form).queryByRole("group", { name: "Что произойдёт" })).toBeNull();
    expect(within(form).getByRole("button", { name: "Создать шаблон" })).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Название"), {
      target: { value: "Скидка по запросу" },
    });
    fireEvent.change(within(form).getByLabelText("Текст — Русский"), {
      target: { value: "{name}, скидку согласует {manager}." },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Создать шаблон" }));
    expect(await screen.findByText("Шаблон создан")).toBeVisible();
    expect(
      await screen.findByRole("link", { name: "Открыть шаблон: Скидка по запросу" }),
    ).toBeVisible();

    fireEvent.click(screen.getByRole("link", { name: "Открыть шаблон: Спасибо за обращение" }));
    panel = await panelEl();
    const edit = await within(panel).findByRole("form", { name: "Изменить шаблон" });
    fireEvent.change(within(edit).getByLabelText("Название"), {
      target: { value: "Благодарность" },
    });
    fireEvent.click(within(edit).getByRole("button", { name: "Сохранить шаблон" }));
    expect(await screen.findByText("Шаблон сохранён")).toBeVisible();
    expect(
      await screen.findByRole("link", { name: "Открыть шаблон: Благодарность" }),
    ).toBeVisible();

    fireEvent.click(await within(await panelEl()).findByRole("button", { name: "Удалить шаблон" }));
    const remove = within(await panelEl()).getByRole("form", { name: "Удалить шаблон" });
    fireEvent.click(within(remove).getByRole("button", { name: "Удалить шаблон" }));
    expect(await screen.findByText("Шаблон удалён")).toBeVisible();
    await waitFor(() => {
      expect(screen.queryByRole("link", { name: "Открыть шаблон: Благодарность" })).toBeNull();
    });
  });

  it("неизвестная подстановка отклоняется CRM — сообщение на экране", async () => {
    await openTelegram("admin@demo.example", "?tab=templates&template=new&panel=open");
    const form = await within(await panelEl()).findByRole("form", { name: "Новый шаблон" });

    fireEvent.change(within(form).getByLabelText("Название"), { target: { value: "Ошибка" } });
    fireEvent.change(within(form).getByLabelText("Текст — Русский"), {
      target: { value: "Привет, {fio}" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Создать шаблон" }));

    expect(await within(form).findByRole("alert")).toHaveTextContent("Значения не приняты");
  });
});

describe("Настройки · Система · Выгрузки CSV", () => {
  function stubDownload() {
    const saved: string[] = [];
    URL.createObjectURL = vi.fn(() => "blob:test");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      saved.push(this.download);
    });
    return saved;
  }

  it("администратор без второй роли: кнопки недоступны, причина названа — нужен раздел данных", async () => {
    await openPage("admin@demo.example", "/admin/exports", "Выгрузки");

    expect(await screen.findByRole("heading", { level: 2, name: "Выгрузки CSV" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Скачать: Сделки" })).toBeDisabled();
    expect(screen.getByText(/нужен раздел «Клиенты · Клиенты»/)).toBeVisible();
    // выгружаются только сделки, без контактов (решение владельца 2026-11-11)
    expect(screen.queryByRole("heading", { level: 3, name: "Лиды" })).toBeNull();
    expect(screen.queryByRole("heading", { level: 3, name: "Клиенты" })).toBeNull();
  });

  it("роль с данными: файл скачивается под именем с датой, фильтры уходят в запрос", async () => {
    const saved = stubDownload();
    await openPage("all@demo.example", "/admin/exports", "Выгрузки");

    const deals = (await screen.findByRole("heading", { level: 3, name: "Сделки" })).closest(
      "article",
    );
    if (!deals) throw new Error("нет карточки сделок");
    fireEvent.click(within(deals).getByRole("button", { name: /Скачать: Сделки/ }));
    expect(await screen.findByText("Файл «deals-20261026-1430.csv» скачан")).toBeVisible();
    expect(saved).toContain("deals-20261026-1430.csv");
    vi.restoreAllMocks();
  });

  it("директор выгрузок не видит: страница фундамента — раздел `admin.system` (ЕВ-2а)", async () => {
    signIn("director@demo.example");
    renderAt("/admin/exports");

    expect(await screen.findByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Скачать: Сделки" })).toBeNull();
  });
});

describe("Admin · Настройки бота: права", () => {
  it("директор: разделы читает, кнопок изменения нет, поля заблокированы", async () => {
    const { router } = await openPage("director@demo.example", "/admin/timing", "Время и сроки");
    const hours = await form("Рабочие часы");
    expect(screen.getByText("Только просмотр")).toBeVisible();
    expect(within(hours).queryByRole("button", { name: /Сохранить/ })).toBeNull();
    expect(screen.queryByRole("group", { name: "Что произойдёт" })).toBeNull();
    expect(await within(hours).findByLabelText("Начало рабочего дня")).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Проверить на последних 50 диалогах/ })).toBeNull();
    router.dispose();
  });

  it("директор: каналы и подключения ему не показываются — «Нет доступа», пункта «Telegram» нет (ЕВ-2а)", async () => {
    signIn("director@demo.example");
    renderAt("/admin/telegram");

    expect(await screen.findByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    expect(screen.queryByRole("tablist", { name: "Разделы Telegram-бота" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Каналы и подключения" })).toBeNull();
  });

  it("менеджер: пункта «Telegram» в меню нет, по прямому адресу — «Нет доступа»; старый адрес бота уводит туда же", async () => {
    signIn("manager@demo.example");
    renderAt("/admin/bot");

    expect(await screen.findByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    expect(screen.queryByRole("link", { name: "Telegram" })).toBeNull();
    expect(screen.queryByRole("tablist", { name: "Разделы Telegram-бота" })).toBeNull();
  });
});
