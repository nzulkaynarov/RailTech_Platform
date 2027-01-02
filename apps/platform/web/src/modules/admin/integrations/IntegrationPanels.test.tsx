import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { readEmployees, writeEmployees } from "../../../mocks/fixtures/employees";
import { readRoles, writeRoles } from "../../../mocks/fixtures/roles";
import { readIntegrations, writeIntegrations } from "../../../mocks/fixtures/integrations";
import { DEMO_WRONG_PASSWORD } from "../../../mocks/fixtures/users";
import { server } from "../../../test/server";
import { openCard, renderAt, signIn, setupIntegrationsTests } from "./testkit";

setupIntegrationsTests();

const PASSWORD = "demo-pass-1";

async function openPanel(card: string, email = "admin@demo.example"): Promise<HTMLElement> {
  signIn(email);
  return openCard(card);
}

/**
 * Читатель фундамента: `admin` — чтение, `admin.system` — страницы открыты (ЕВ-2а). Директору страницы фундамента не показываются,
 * поэтому «только чтение» панелей проверяется на пользовательской роли с этими двумя разделами.
 */
const READER = "manager@demo.example";
function seedSystemReader(): void {
  writeRoles([
    ...readRoles(),
    {
      id: "51",
      name: "Читатель фундамента",
      description: "",
      system: false,
      version: 1,
      access: { "dashboard.queue": "full", admin: "read", "admin.system": "full" },
      restricted_fields: [],
      updated_at: "2026-10-26T00:00:00.000Z",
    },
  ]);
  writeEmployees(
    readEmployees().map((e) => (e.id === "u-demo-manager" ? { ...e, role_ids: ["51"] } : e)),
  );
}

/** Подключение бота — Настройки · Каналы связи · Telegram, вкладка «Подключение» (SET-IA), не боковое окно «Подключений». */
async function openBotConnection(email = "admin@demo.example"): Promise<HTMLElement> {
  signIn(email);
  renderAt("/admin/telegram");
  return screen.findByRole("tabpanel");
}

function type(label: string | RegExp, value: string, root: HTMLElement = document.body) {
  fireEvent.change(within(root).getByLabelText(label), { target: { value } });
}

/** Кнопка antd в загрузке держит значок «loading» в имени, пока идёт его анимация — имя ищем по хвосту. */
function press(root: HTMLElement, name: string) {
  fireEvent.click(within(root).getByRole("button", { name: new RegExp(`(^|loading)${name}$`) }));
}

function attention(): HTMLElement {
  const section = screen
    .getByRole("heading", { level: 2, name: "Требует внимания" })
    .closest("section");
  if (!section) throw new Error("нет раздела «Требует внимания»");
  return section;
}

function submitPassword(form: HTMLElement, password = PASSWORD) {
  type("Ваш пароль администратора", password, form);
}

describe("Telegram в «Подключениях» — карточка ведёт на страницу канала (SET-IA)", () => {
  it("«Открыть» у Telegram, Почты и Расходов — их страницы, а не боковое окно", async () => {
    signIn("admin@demo.example");
    renderAt("/admin/integrations");
    expect(await screen.findByRole("link", { name: "Открыть: Telegram" })).toHaveAttribute(
      "href",
      "/admin/telegram",
    );
    expect(screen.getByRole("link", { name: "Открыть: Почта" })).toHaveAttribute(
      "href",
      "/admin/mail",
    );
    expect(screen.getByRole("link", { name: "Открыть: Расходы" })).toHaveAttribute(
      "href",
      "/admin/ai-spend",
    );
  });
});

describe("карточка ERP", () => {
  it("состояние сопряжения с масками; «Проверить связь» отвечает словами", async () => {
    const side = await openPanel("erp");

    expect(await within(side).findByText("Сопряжена")).toBeVisible();
    expect(within(side).getByText("http://erp-backend:8000")).toBeVisible();
    expect(within(side).getByText("•••• 9f3c")).toBeVisible();
    expect(within(side).getByText("•••• 77de")).toBeVisible();

    fireEvent.click(within(side).getByRole("button", { name: "Проверить связь" }));

    expect(await within(side).findByText("ERP отвечает")).toBeVisible();
    expect(within(side).getByText(/версия 1\.9\.0/)).toBeVisible();
  });

  it("подключить ERP: неверный пароль и неверный адрес — словами у формы; поля для кода нет; успех — сопряжение и проверка", async () => {
    const side = await openPanel("erp");
    fireEvent.click(await within(side).findByRole("button", { name: "Подключить заново" }));
    const form = within(side).getByRole("form", { name: "Подключить ERP" });
    expect(within(form).getByRole("button", { name: "Подключить ERP" })).toBeDisabled();

    submitPassword(form, DEMO_WRONG_PASSWORD);
    press(form, "Подключить ERP");
    expect(await within(form).findByRole("alert")).toHaveTextContent("Пароль указан неверно.");
    expect(within(form).getByLabelText("Ваш пароль администратора")).toHaveAttribute(
      "aria-invalid",
      "true",
    );

    // код сопряжения Платформа берёт у ERP сама: поля для него нет
    expect(within(form).queryByLabelText(/код сопряжения/i)).toBeNull();
    type("Адрес ERP", "erp.local", form);
    submitPassword(form);
    press(form, "Подключить ERP");
    await waitFor(() => {
      expect(within(form).getByRole("alert")).toHaveTextContent("Адрес ERP указан неверно.");
    });

    type("Адрес ERP", "http://erp-backend:8000", form);
    press(form, "Подключить ERP");
    expect(await within(side).findByText("Сопряжение выполнено.")).toBeVisible();
    expect(await within(side).findByText("ERP отвечает")).toBeVisible();
    // ключи обновились: в панели только маска, ни кода, ни пароля
    await waitFor(() => {
      expect(within(side).getByText("•••• 5a1d")).toBeVisible();
    });
    // форма закрыта, пароль из неё ушёл: при повторном открытии поле пустое
    expect(within(side).queryByRole("form", { name: "Подключить ERP" })).not.toBeInTheDocument();
    // итог остаётся на панели и после закрытия формы
    expect(within(side).getByText("Сопряжение выполнено.")).toBeVisible();
    fireEvent.click(within(side).getByRole("button", { name: "Подключить заново" }));
    const again = within(side).getByRole("form", { name: "Подключить ERP" });
    expect(within(again).getByLabelText("Ваш пароль администратора")).toHaveValue("");
  });

  it("ротация ключа: блок «Что произойдёт», пароль, итог; на карточке — переход на новые ключи", async () => {
    const side = await openPanel("erp");
    fireEvent.click(await within(side).findByRole("button", { name: "Ротация ключа" }));
    const form = within(side).getByRole("form", { name: "Ротация ключей ERP" });

    submitPassword(form);
    press(form, "Обновить ключи");

    expect(await within(side).findByText("Ключи обновлены.")).toBeVisible();
    expect(await screen.findByText("Идёт переход на новые ключи")).toBeVisible();
    expect(within(side).getByText("•••• e7b2")).toBeVisible();
    expect(
      within(side).queryByRole("form", { name: "Ротация ключей ERP" }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(side).getByRole("button", { name: "Ротация ключа" }));
    expect(
      within(within(side).getByRole("form", { name: "Ротация ключей ERP" })).getByLabelText(
        "Ваш пароль администратора",
      ),
    ).toHaveValue("");
  });
});

describe("карточка Telegram", () => {
  it("токен: ввод, маска, ошибки; сохранённый токен на экране не остаётся", async () => {
    const side = await openBotConnection();
    expect(await within(side).findByText("@demo_railtech_bot")).toBeVisible();
    expect(within(side).getByText("•••• Qw7x")).toBeVisible();

    fireEvent.click(within(side).getByRole("button", { name: "Сменить токен" }));
    const form = within(side).getByRole("form", { name: "Токен бота" });
    expect(within(form).getByRole("button", { name: "Сохранить токен" })).toBeDisabled();

    const token = `12345:${"abcdefghijklmnopqrstuvwxyz".slice(0, 20)}Zk9m`;
    type("Токен бота", "bad-0000000000000000000000", form);
    submitPassword(form);
    press(form, "Сохранить токен");
    expect(await within(form).findByRole("alert")).toHaveTextContent("Telegram не принял токен");

    type("Токен бота", token, form);
    press(form, "Сохранить токен");
    expect(await screen.findByText("Токен сохранён")).toBeVisible();
    await waitFor(() => {
      expect(within(side).getByText("•••• Zk9m")).toBeVisible();
    });
    expect(within(side).queryByRole("form", { name: "Токен бота" })).not.toBeInTheDocument();
    expect(document.body.textContent).not.toContain(token);
  });

  it("боту без права приглашать — строка «нужно право»", async () => {
    const state = readIntegrations();
    writeIntegrations({ ...state, telegram: { ...state.telegram, channel_can_invite: false } });
    const side = await openBotConnection();
    expect(
      await within(side).findByText("Боту нужно право приглашать пользователей в канал."),
    ).toBeVisible();
  });

  it("с правом приглашать строки «нужно право» нет", async () => {
    const state = readIntegrations();
    writeIntegrations({ ...state, telegram: { ...state.telegram, channel_can_invite: true } });
    const side = await openBotConnection();
    expect(await within(side).findByText("Канал команды")).toBeVisible();
    expect(
      within(side).queryByText("Боту нужно право приглашать пользователей в канал."),
    ).toBeNull();
  });

  it("канал команды: список чатов, подключить, тестовое сообщение", async () => {
    const side = await openBotConnection();
    expect(await within(side).findByText("Подключён: Команда RailTech (демо)")).toBeVisible();

    fireEvent.click(
      await within(side).findByRole("button", {
        name: "Подключить канал: Склад и логистика (демо)",
      }),
    );
    expect(await within(side).findByText("Подключён: Склад и логистика (демо)")).toBeVisible();

    fireEvent.click(within(side).getByRole("button", { name: "Тестовое сообщение" }));
    expect(await screen.findByText("Тестовое сообщение отправлено в канал")).toBeVisible();
  });

  it("профиль бота: счётчик, слишком длинный текст блокирует сохранение, сохранение публикует", async () => {
    const side = await openBotConnection();
    const name = await within(side).findByLabelText("Имя бота");
    expect(name).toHaveValue("RailTech Помощник");

    fireEvent.change(name, { target: { value: "Б".repeat(65) } });
    expect(
      await within(side).findByText("Текст длиннее допустимого: сократите отмеченные поля."),
    ).toBeVisible();
    expect(within(side).getByRole("button", { name: "Сохранить и опубликовать" })).toBeDisabled();

    fireEvent.change(name, { target: { value: "RailTech Бот" } });
    fireEvent.click(within(side).getByRole("button", { name: "Сохранить и опубликовать" }));
    expect(await screen.findByText("Профиль бота сохранён")).toBeVisible();
    expect(await within(side).findByText(/Опубликовано в Telegram:/)).toBeVisible();
  });
});

describe("карточка «Почта»", () => {
  it("логин не задан: говорит об этом своими словами, ответ сервера — только под «Подробности»", async () => {
    server.use(
      http.post("*/admin/integrations/smtp/check", () =>
        HttpResponse.json({ server: "mx.demo.example", authenticated: false, latency_ms: 85 }),
      ),
      http.get("*/admin/integrations/smtp", () =>
        HttpResponse.json({ ...readIntegrations().smtp, username: null }),
      ),
    );
    const side = await openPanel("mail");
    fireEvent.click(await within(side).findByRole("button", { name: "Проверить связь" }));
    expect(
      await within(side).findByText("Логин не задан — укажите его в «Настроить SMTP»"),
    ).toBeVisible();
    expect(within(side).queryByText("Соединение есть, но вход не выполнен")).toBeNull();
    expect(within(side).getByText(/mx\.demo\.example/)).not.toBeVisible();
  });

  it("журнал: «Не дошло» только у письма, не дошедшего получателю; отчёт о копии — нейтрально с адресом", async () => {
    const side = await openPanel("mail");
    const log = await within(side).findByRole("list", { name: "Журнал доставки" });
    const item = (subject: string) => {
      const found = within(log).getByText(subject).closest("li");
      if (!found) throw new Error(`нет строки ${subject}`);
      return within(found);
    };
    const copy = item("Коммерческое предложение КП-2026/121");
    expect(copy.getByText("Отправлено")).toBeVisible();
    expect(
      copy.getByText(
        /^Отчёт почтового сервера по адресу copy@demo-trade\.example: такого ящика нет ·/,
      ),
    ).toBeVisible();
    expect(copy.queryByText(/Не дошло/)).toBeNull();
    const main = item("Мы получили ваш запрос");
    expect(main.getByText("Не дошло")).toBeVisible();
    expect(main.getByText(/^Не дошло: /)).toBeVisible();
    expect(main.queryByText("Отправлено")).toBeNull();
  });

  it("проверить связь, «Проверить отправку» с итогом словами; журнал доставки CRM и ERP, фильтр по статусу", async () => {
    const side = await openPanel("mail");
    expect(await within(side).findByText("smtp.demo.example:587")).toBeVisible();
    expect(within(side).getByText("•••• k3Zp")).toBeVisible();

    fireEvent.click(within(side).getByRole("button", { name: "Проверить связь" }));
    expect(await within(side).findByText("Сервер принял соединение и вход")).toBeVisible();

    fireEvent.click(within(side).getByRole("button", { name: "Проверить отправку" }));
    expect(
      await within(side).findByText(
        "Письмо отправлено на admin@demo.example: почтовый сервер его принял.",
      ),
    ).toBeVisible();
    await waitFor(() => {
      const log = within(side).getByRole("list", { name: "Журнал доставки" });
      expect(within(log).getByText("Тестовое письмо")).toBeVisible();
    });

    // W18A-P1: письма ERP — в том же журнале, с источником и назначением словами
    const log = within(side).getByRole("list", { name: "Журнал доставки" });
    expect(within(log).getByText("ERP · КП клиенту · вложение: 1")).toBeVisible();
    // код шаблона `web_confirmation` — словами, не сырым кодом (СЦ-7, N22)
    expect(within(log).getByText("CRM · Подтверждение запроса")).toBeVisible();
    expect(
      within(log).getByText("Причина: Почтовый сервер отклонил письмо (ответ сервера 550)"),
    ).toBeVisible();

    // фильтр: только ошибки
    fireEvent.mouseDown(within(side).getByLabelText("Показать"));
    fireEvent.click(await screen.findByTitle("Ошибка"));
    await waitFor(() => {
      const filtered = within(side).getByRole("list", { name: "Журнал доставки" });
      expect(within(filtered).queryByText("Тестовое письмо")).not.toBeInTheDocument();
      expect(within(filtered).getByText("Оповещение о сбое сервиса")).toBeVisible();
    });
    expect(within(side).getByText("Причина: Почтовый сервер не отвечает")).toBeVisible();
  });

  it("настройки SMTP: пароль SMTP и пароль администратора, ошибка поля, сохранение", async () => {
    const side = await openPanel("mail");
    fireEvent.click(await within(side).findByRole("button", { name: "Настроить SMTP" }));
    const form = within(side).getByRole("form", { name: "Настройки SMTP" });

    type("Сервер (хост)", "bad host", form);
    submitPassword(form);
    press(form, "Сохранить настройки");
    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "Сервер почты указан неверно.",
    );

    type("Сервер (хост)", "smtp2.demo.example", form);
    type("Пароль SMTP", "new-smtp-secret-9z1q", form);
    press(form, "Сохранить настройки");
    expect(await screen.findByText("Настройки почты сохранены")).toBeVisible();
    await waitFor(() => {
      expect(within(side).getByText("smtp2.demo.example:587")).toBeVisible();
      expect(within(side).getByText("•••• 9z1q")).toBeVisible();
    });
    expect(document.body.textContent).not.toContain("new-smtp-secret-9z1q");
  });

  /** «Письма ждут отправки»: открыть список и записать, что уходит на сервер. */
  async function openWaiting(count: number) {
    const state = readIntegrations();
    writeIntegrations({ ...state, smtp: { ...state.smtp, missed: count } });
    const sent: { url: string; body: unknown }[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "POST" && request.url.includes("/smtp/missed")) {
        sent.push({ url: new URL(request.url).pathname, body: await request.clone().json() });
      }
    });
    const side = await openPanel("mail");
    const note = await within(side).findByText(
      `Не ушли, пока почта не была настроена: ${String(count)}`,
    );
    const alert = note.closest(".ant-alert") as HTMLElement;
    fireEvent.click(within(alert).getByRole("button", { name: "Посмотреть" }));
    const drawer = await screen.findByRole("dialog", { name: "Письма ждут отправки" });
    await within(drawer).findAllByRole("listitem");
    return { side, drawer, sent };
  }

  it("список ждущих: кому, о чём и по видам; уходят только отмеченные (СЦ-3)", async () => {
    const { side, drawer, sent } = await openWaiting(3);
    expect(within(drawer).getByText("Уйдут почтой с адреса noreply@demo.example")).toBeVisible();
    expect(within(drawer).getByText("buh@demo-buyer.example")).toBeVisible();
    expect(within(drawer).getByText("Напоминание об оплате по счёту")).toBeVisible();
    expect(
      within(drawer).getByRole("checkbox", { name: /Приглашение в кабинет · 1/ }),
    ).toBeChecked();
    expect(within(drawer).getAllByText(/ждёт дней: \d+/)).toHaveLength(3);
    expect(sent).toHaveLength(0);

    // снять вид целиком
    fireEvent.click(within(drawer).getByRole("checkbox", { name: /Напоминание об оплате · 1/ }));
    press(drawer, "Отправить: 2");
    expect(await screen.findByText("Отправлено в очередь: 2")).toBeInTheDocument();
    expect(sent).toEqual([
      { url: "/api/v1/admin/integrations/smtp/missed", body: { ids: [901, 902] } },
    ]);
    expect(await within(side).findByText("Не ушли, пока почта не была настроена: 1")).toBeVisible();
  });

  it("«Не отправлять» — с подтверждением, только отмеченные", async () => {
    const { side, drawer, sent } = await openWaiting(2);
    fireEvent.click(within(drawer).getByRole("checkbox", { name: /Демо Трейд/ }));
    press(drawer, "Не отправлять: 1");
    const title = await screen.findByText("Не отправлять выбранные: 1?");
    const confirm = title.closest(".ant-modal") as HTMLElement;
    expect(sent).toHaveLength(0);
    press(confirm, "Не отправлять");
    expect(await screen.findByText("Убрано из очереди: 1")).toBeInTheDocument();
    expect(sent).toEqual([
      { url: "/api/v1/admin/integrations/smtp/missed/cancel", body: { ids: [900] } },
    ]);
    expect(await within(side).findByText("Не ушли, пока почта не была настроена: 1")).toBeVisible();
  });

  it("ничего не отмечено — отправить и убрать нельзя", async () => {
    const { drawer } = await openWaiting(1);
    fireEvent.click(within(drawer).getByRole("checkbox", { name: /buh@demo-buyer/ }));
    expect(within(drawer).getByRole("button", { name: "Отправить: 0" })).toBeDisabled();
    expect(within(drawer).getByRole("button", { name: "Не отправлять: 0" })).toBeDisabled();
    expect(within(drawer).getByText("Отметьте хотя бы одно письмо.")).toBeVisible();
  });

  const LETTER = {
    id: 900,
    kind: "portal_invitation",
    to_name: "Демо Трейд",
    to_email: "office@demo-trade.example",
    subject: "Приглашение в кабинет клиента",
    created_at: "2026-01-01T09:00:00Z",
    previous_email: null,
    link_expired: false,
    unreadable: false,
  };

  function waitingAre(items: (typeof LETTER | Record<string, unknown>)[]) {
    server.use(
      http.get("*/admin/integrations/smtp/missed", () => HttpResponse.json({ items, kinds: [] })),
    );
  }

  async function openList(count: number) {
    const state = readIntegrations();
    writeIntegrations({ ...state, smtp: { ...state.smtp, missed: count } });
    const side = await openPanel("mail");
    fireEvent.click(await within(side).findByRole("button", { name: "Посмотреть" }));
    return screen.findByRole("dialog", { name: "Письма ждут отправки" });
  }

  it("не выпущенное приглашение: окно остаётся, сколько ушло и почему не ушло", async () => {
    waitingAre([LETTER]);
    server.use(
      http.post("*/admin/integrations/smtp/missed", () =>
        HttpResponse.json({
          queued: 0,
          failed: [{ id: 900, to_email: LETTER.to_email, reason: "erp_unavailable" }],
        }),
      ),
    );
    const drawer = await openList(1);
    await within(drawer).findByRole("checkbox", { name: /Демо Трейд/ });
    press(drawer, "Отправить: 1");
    const said = await within(drawer).findByRole("alert");
    expect(said).toHaveTextContent("Отправлено: 0, остаются в списке: 1");
    expect(said).toHaveTextContent(
      "office@demo-trade.example — ERP не ответила — письмо могло уйти",
    );
    expect(screen.queryByText(/Отправлено в очередь/)).toBeNull();
    expect(within(drawer).getByRole("checkbox", { name: /Демо Трейд/ })).toBeChecked();
  });

  it("неработающая ссылка не отмечена сама, без адреса не отмечено, смена адреса видна", async () => {
    waitingAre([
      { ...LETTER, id: 901, to_name: "Старая ссылка", link_expired: true },
      { ...LETTER, id: 902, to_name: "Без почты", to_email: "" },
      { ...LETTER, id: 903, to_name: "Новый адрес", previous_email: "old@demo-trade.example" },
    ]);
    const drawer = await openList(3);
    const dead = await within(drawer).findByRole("checkbox", { name: /Старая ссылка/ });
    expect(dead).not.toBeChecked();
    expect(within(drawer).getByText("Ссылка в письме уже не работает")).toBeVisible();
    expect(within(drawer).getByRole("checkbox", { name: /Без почты/ })).not.toBeChecked();
    expect(within(drawer).getByText(/old@demo-trade\.example/)).toBeVisible();
    expect(within(drawer).getByRole("button", { name: "Отправить: 1" })).toBeEnabled();
    fireEvent.click(dead);
    expect(within(drawer).getByRole("button", { name: "Отправить: 2" })).toBeEnabled();
  });

  it("отметка всего вида не берёт письмо с неработающей ссылкой, снятие — убирает и его", async () => {
    waitingAre([LETTER, { ...LETTER, id: 901, to_name: "Старая ссылка", link_expired: true }]);
    const drawer = await openList(2);
    const dead = await within(drawer).findByRole("checkbox", { name: /Старая ссылка/ });
    const group = within(drawer).getByRole("checkbox", { name: /· 2$/ });
    expect(group).toBeChecked();
    fireEvent.click(group);
    expect(within(drawer).getByRole("button", { name: "Отправить: 0" })).toBeDisabled();
    fireEvent.click(group);
    expect(dead).not.toBeChecked();
    expect(within(drawer).getByRole("button", { name: "Отправить: 1" })).toBeEnabled();
    fireEvent.click(dead);
    fireEvent.click(group);
    expect(dead).not.toBeChecked();
    expect(within(drawer).getByRole("button", { name: "Не отправлять: 0" })).toBeDisabled();
  });

  it("без адреса и с нечитаемым текстом — только «Не отправлять»", async () => {
    let cancelled: unknown;
    waitingAre([
      { ...LETTER, id: 902, to_name: "Без почты", to_email: "" },
      { ...LETTER, id: 904, to_name: "Не читается", unreadable: true },
    ]);
    server.use(
      http.post("*/admin/integrations/smtp/missed/cancel", async ({ request }) => {
        cancelled = await request.json();
        return HttpResponse.json({ cancelled: 2 });
      }),
    );
    const drawer = await openList(2);
    fireEvent.click(await within(drawer).findByRole("checkbox", { name: /Без почты/ }));
    fireEvent.click(within(drawer).getByRole("checkbox", { name: /Не читается/ }));
    expect(within(drawer).getByRole("button", { name: "Отправить: 0" })).toBeDisabled();
    press(drawer, "Не отправлять: 2");
    const title = await screen.findByText("Не отправлять выбранные: 2?");
    const confirm = title.closest(".ant-modal") as HTMLElement;
    press(confirm, "Не отправлять");
    await waitFor(() => {
      expect(cancelled).toEqual({ ids: [902, 904] });
    });
  });

  it("пустое окно говорит словами, а не ключом перевода", async () => {
    waitingAre([]);
    const drawer = await openList(1);
    expect(
      await within(drawer).findByText("Всё уже отправлено или убрано из списка"),
    ).toBeVisible();
    expect(drawer.textContent).not.toContain("mail.waiting");
  });

  it("письма документов (КП) пачкой не уходят: строка с числом и ссылка на «Отправленные»", async () => {
    const state = readIntegrations();
    writeIntegrations({ ...state, smtp: { ...state.smtp, missed: 1, documents_missed: 2 } });
    const side = await openPanel("mail");
    const note = await within(side).findByText("Документы отправьте из их карточек: 2");
    const alert = note.closest(".ant-alert") as HTMLElement;
    expect(within(alert).getByRole("link", { name: "Отправленные" })).toHaveAttribute(
      "href",
      "/eds/mail?tab=sent",
    );
  });

  it("пропущенных писем нет или только чтение — предложения нет", async () => {
    const state = readIntegrations();
    writeIntegrations({ ...state, smtp: { ...state.smtp, missed: 2 } });
    const side = await (seedSystemReader(), openPanel("mail", READER));
    await within(side).findByText("smtp.demo.example:587");
    expect(within(side).queryByText(/Не ушли, пока почта не была настроена/)).toBeNull();
  });
});

describe("карточка «Внешние сервисы»", () => {
  it("«Проверить» обновляет сервис; выключатель — «Что произойдёт», пароль, затем включить", async () => {
    const side = await openPanel("services");
    expect(await within(side).findByText("Telegram Bot API")).toBeVisible();

    fireEvent.click(within(side).getByRole("button", { name: "Проверить сервис: Почта (SMTP)" }));
    await waitFor(() => {
      expect(within(side).queryByText(/В очереди 3 письма/)).not.toBeInTheDocument();
    });

    fireEvent.click(
      within(side).getByRole("button", { name: "Выключить сервис: Telegram Bot API" }),
    );
    const form = within(side).getByRole("form", { name: "Выключить сервис: Telegram Bot API" });
    type("Причина (попадёт в журнал)", "профилактика", form);
    submitPassword(form, DEMO_WRONG_PASSWORD);
    press(form, "Выключить сервис");
    expect(await within(form).findByRole("alert")).toHaveTextContent("Пароль указан неверно.");

    submitPassword(form);
    press(form, "Выключить сервис");
    expect(await within(side).findByText("выключено вручную")).toBeVisible();
    expect(within(side).getByText("Причина: профилактика")).toBeVisible();
    // на карточке Telegram — пометка, в «Требует внимания» — строка
    await waitFor(() => {
      expect(within(attention()).getByText(/Сервис выключен вручную/)).toBeVisible();
    });

    fireEvent.click(
      within(side).getByRole("button", { name: "Включить сервис: Telegram Bot API" }),
    );
    const enable = within(side).getByRole("form", { name: "Включить сервис: Telegram Bot API" });
    submitPassword(enable);
    press(enable, "Включить сервис");
    await waitFor(() => {
      expect(within(side).queryByText("выключено вручную")).not.toBeInTheDocument();
    });
  });

  it("«Журнал ИИ» — одна строка: простыми словами, без названия поставщика и без «шлюза»", async () => {
    const side = await openPanel("services");
    const row = (await within(side).findByText("Журнал ИИ")).closest("li") as HTMLElement;
    expect(within(side).getAllByText("Журнал ИИ")).toHaveLength(1);
    expect(row).not.toHaveTextContent(/Langfuse/);
    expect(
      within(row).getByText(/Журнал ИИ не ведётся: модели вызываются, а записи не появляются/),
    ).toBeVisible();
    expect(
      within(row).getByText(/Отправьте ему: «Проверить, что сервис журнала ИИ запущен/),
    ).toBeVisible();
    expect(row).not.toHaveTextContent(/шлюз|обработчик|litellm/i);
    expect(within(row).getByRole("button", { name: "Выключить сервис: Журнал ИИ" })).toBeVisible();
  });

  it("у сервиса без выключателя кнопки «Выключить» нет", async () => {
    const side = await openPanel("services");
    await within(side).findByText("Хранилище файлов (S3)");
    expect(
      within(side).queryByRole("button", { name: "Выключить сервис: Хранилище файлов (S3)" }),
    ).not.toBeInTheDocument();
    expect(
      within(side).getByRole("button", { name: "Проверить сервис: Хранилище файлов (S3)" }),
    ).toBeVisible();
  });
});

describe("карточка «Модели ИИ»", () => {
  it("проверка модели, смена с ключом (ключ не показывается), сброс", async () => {
    const side = await openPanel("models");
    expect(await within(side).findByText("Поиск по базе знаний")).toBeVisible();
    // сырой текст провайдера в строках ролей — только под «Техническими подробностями» (свёрнуто)
    expect(within(side).queryAllByText("401: ключ отклонён провайдером")).toHaveLength(0);
    const embedRow = within(side).getByText("Поиск по базе знаний").closest("li");
    fireEvent.click(
      within(embedRow as HTMLElement).getByRole("button", { name: "Технические подробности" }),
    );
    expect(
      within(embedRow as HTMLElement).getByText("401: ключ отклонён провайдером"),
    ).toBeVisible();
    // маска ключа: источник и последние 4 символа, сам ключ не приходит
    const dialog = within(side).getByText("Диалог с клиентом").closest("li");
    expect(within(dialog as HTMLElement).getByText("•••• 77aa")).toBeVisible();
    expect(within(dialog as HTMLElement).getByText(/задан в Платформе/)).toBeVisible();
    const qualifier = within(side).getByText("Квалификатор лида").closest("li");
    expect(within(qualifier as HTMLElement).getByText(/из настроек сервера/)).toBeVisible();

    fireEvent.click(
      within(side).getByRole("button", { name: "Проверить модель: Поиск по базе знаний" }),
    );
    const confirm = within(side).getByRole("form", {
      name: "Проверка модели «Поиск по базе знаний»",
    });
    // запроса к модели без подтверждения нет
    expect(within(side).queryByText(/не ответила/)).not.toBeInTheDocument();
    press(confirm, "Проверить модель");
    expect(
      await within(side).findByText("Модель «Поиск по базе знаний» не ответила"),
    ).toBeVisible();

    fireEvent.click(
      within(side).getByRole("button", { name: "Сменить модель: Поиск по базе знаний" }),
    );
    const form = within(side).getByRole("form", { name: "Сменить модель: Поиск по базе знаний" });
    type("Модель", "embedding-demo-2", form);
    fireEvent.click(within(form).getByRole("button", { name: "Отдельный ключ для этой роли" }));
    type("Отдельный ключ роли", "demo-provider-key-91zx", form);
    submitPassword(form);
    press(form, "Сменить модель");

    expect(
      await within(side).findByText("Модель сменена: openai · embedding-demo-2"),
    ).toBeVisible();
    expect(
      within(side).getByText("Ключ задан в Платформе и хранится зашифрованным."),
    ).toBeVisible();
    expect(
      within(side).getByText("Для поиска по базе знаний нужна переиндексация документов."),
    ).toBeVisible();
    expect(document.body.textContent).not.toContain("demo-provider-key-91zx");
    const embed = within(side).getByText("Поиск по базе знаний").closest("li");
    await waitFor(() => {
      expect(within(embed as HTMLElement).getByText("•••• 91zx")).toBeVisible();
    });
    // у партнёра остаётся роль с проблемой («Проверка качества») — строка группы пока на месте
    expect(within(attention()).getByText(/Ключ OpenAI отклонён/)).toBeVisible();

    fireEvent.click(
      within(side).getByRole("button", { name: "Сбросить модель: Диалог с клиентом" }),
    );
    const reset = within(side).getByRole("form", { name: "Сбросить модель: Диалог с клиентом" });
    submitPassword(reset);
    press(reset, "Сбросить к значению по умолчанию");
    expect(await within(side).findByText("Используется ключ из настроек сервера.")).toBeVisible();
    await waitFor(() => {
      const row = within(side).getByText("Диалог с клиентом").closest("li");
      expect(within(row as HTMLElement).queryByText("•••• 77aa")).not.toBeInTheDocument();
      expect(
        within(row as HTMLElement).getByText("Ключ: из настроек сервера", { selector: "p" }),
      ).toBeVisible();
    });
  });

  it("«Сменить»: поле «Модель» без префикса провайдера, подсказка с примером", async () => {
    const side = await openPanel("models");
    const row = (await within(side).findByText("Диалог с клиентом")).closest("li");
    // в строке роли — имя без префикса, хотя CRM отдаёт «anthropic/claude-demo-chat»
    expect(within(row as HTMLElement).getByText(/anthropic · claude-demo-chat/)).toBeVisible();
    expect(within(row as HTMLElement).queryByText(/anthropic\/claude-demo-chat/)).toBeNull();

    fireEvent.click(
      within(side).getByRole("button", { name: "Сменить модель: Диалог с клиентом" }),
    );
    const form = within(side).getByRole("form", { name: "Сменить модель: Диалог с клиентом" });
    expect(within(form).getByLabelText("Модель")).toHaveValue("claude-demo-chat");
    expect(within(form).getByLabelText("Модель")).not.toHaveAttribute("aria-invalid");
    expect(within(form).getByText(/Префикс «anthropic\/» вводить не нужно/)).toBeVisible();
  });

  it("«Сменить»: префикс выбранного провайдера принимается", async () => {
    const side = await openPanel("models");
    fireEvent.click(
      await within(side).findByRole("button", { name: "Сменить модель: Диалог с клиентом" }),
    );
    const form = within(side).getByRole("form", { name: "Сменить модель: Диалог с клиентом" });
    type("Модель", "anthropic/claude-demo-chat-2", form);
    fireEvent.click(within(form).getByRole("button", { name: "Отдельный ключ для этой роли" }));
    type("Отдельный ключ роли", "demo-provider-key-91zx", form);
    submitPassword(form);
    press(form, "Сменить модель");

    expect(
      await within(side).findByText("Модель сменена: anthropic · claude-demo-chat-2"),
    ).toBeVisible();
  });

  it("«Сменить»: чужой префикс — 422 по полю: подсвечено, понятный текст, ключ и пароль на месте", async () => {
    const side = await openPanel("models");
    fireEvent.click(
      await within(side).findByRole("button", { name: "Сменить модель: Диалог с клиентом" }),
    );
    const form = within(side).getByRole("form", { name: "Сменить модель: Диалог с клиентом" });
    type("Модель", "openai/gpt-demo", form);
    fireEvent.click(within(form).getByRole("button", { name: "Отдельный ключ для этой роли" }));
    type("Отдельный ключ роли", "demo-provider-key-91zx", form);
    submitPassword(form);
    press(form, "Сменить модель");

    const alert = await within(form).findByRole("alert");
    expect(alert).toHaveTextContent(/Имя модели не принято/);
    expect(alert).not.toHaveTextContent("Проверьте заполнение полей");
    const field = within(form).getByLabelText("Модель");
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(field.getAttribute("aria-describedby")).toContain("model-dialog-model-error");
    expect(field.closest(".ant-input")).toHaveClass("ant-input-status-error");
    expect(within(form).getByLabelText("Отдельный ключ роли")).not.toHaveAttribute("aria-invalid");
    // секретные поля не очищаются: исправить имя и отправить снова можно без повторного ввода
    expect(within(form).getByLabelText("Отдельный ключ роли")).toHaveValue(
      "demo-provider-key-91zx",
    );
    expect(within(form).getByLabelText("Ваш пароль администратора")).toHaveValue(PASSWORD);

    type("Модель", "claude-demo-chat-2", form);
    press(form, "Сменить модель");
    expect(
      await within(side).findByText("Модель сменена: anthropic · claude-demo-chat-2"),
    ).toBeVisible();
  });

  it("читатель фундамента читает модели и маску ключа, кнопок изменения нет", async () => {
    const side = await (seedSystemReader(), openPanel("models", READER));
    expect(await within(side).findByText("Диалог с клиентом")).toBeVisible();
    expect(within(side).getAllByText("•••• 77aa").length).toBeGreaterThan(0);
    expect(
      within(side).queryByRole("button", { name: /^(Проверить|Сменить|Сбросить) модель/ }),
    ).not.toBeInTheDocument();
  });
});

describe("карточка «Хранилище и бэкапы»", () => {
  it("копии и «Сделать копию сейчас» с блоком «Что произойдёт»", async () => {
    const side = await openPanel("storage");
    expect(await within(side).findByText("crm-2026-10-26.dump")).toBeVisible();
    expect(within(side).getByText("свежая")).toBeVisible();

    fireEvent.click(within(side).getByRole("button", { name: "Сделать копию сейчас" }));
    const form = within(side).getByRole("form", { name: "Копия вне расписания" });
    press(form, "Запросить копию");

    expect(await screen.findByText("Запрос на копию отправлен")).toBeVisible();
    expect(await within(side).findByText(/Копия по запросу ожидает сервис бэкапа/)).toBeVisible();
    expect(within(side).getByRole("button", { name: "Сделать копию сейчас" })).toBeDisabled();
  });

  it("читатель фундамента читает файлы и копии, «Сделать копию» нет", async () => {
    const side = await (seedSystemReader(), openPanel("storage", READER));
    expect(await within(side).findByText("Хранилище файлов (S3)")).toBeVisible();
    expect(await within(side).findByText("crm-2026-10-26.dump")).toBeVisible();
    expect(
      within(side).queryByRole("button", { name: "Сделать копию сейчас" }),
    ).not.toBeInTheDocument();
  });
});

describe("«Внешняя копия бэкапов» в «Хранилище» (OPS-GDRIVE-2, OPS-YADISK)", () => {
  const PRIVATE = "-----BEGIN PRIVATE KEY-----\\nMIIE-demo-SECRET-BODY\\n-----END PRIVATE KEY-----";
  // Пароль приложения Яндекса — 16 строчных латинских букв; здесь заведомо фиктивный, из частей.
  const APP_PASSWORD = "demo" + "demo" + "demo" + "test";
  const keyFile = (content: string) =>
    new File([content], "rt-backups-1a2b.json", { type: "application/json" });
  const KEY = JSON.stringify({
    type: "service_account",
    client_email: "rt-offsite-backup@rt-backups.iam.gserviceaccount.com",
    private_key_id: "0123456789abcdef1a2b",
    private_key: PRIVATE,
  });
  const offsiteSection = async (side: HTMLElement) =>
    (await within(side).findByRole("heading", { name: "Внешняя копия бэкапов" })).closest(
      "section",
    ) as HTMLElement;

  it("не настроено: по умолчанию Яндекс Диск, шаги в Яндекс ID; пароль приложения не показывается", async () => {
    const side = await openPanel("storage");
    const section = await offsiteSection(side);
    expect(await within(section).findByText("Не настроено")).toBeVisible();
    expect(within(section).getByText(/Владелец компании/)).toBeVisible();
    expect(within(section).getByRole("button", { name: "Проверить" })).toBeDisabled();

    fireEvent.click(within(section).getByRole("button", { name: "Настроить" }));
    const form = within(section).getByRole("form", { name: "Подключение внешней копии" });
    expect(within(form).getByRole("radio", { name: "Яндекс Диск (рекомендуется)" })).toBeChecked();
    const steps = within(form).getByRole("list", { name: /Подготовка в Яндексе/ });
    expect(within(steps).getAllByRole("listitem")).toHaveLength(4);
    expect(within(steps).getByRole("link", { name: "Пароли приложений" })).toHaveAttribute(
      "href",
      "https://id.yandex.ru/security/app-passwords",
    );
    expect(within(form).getByLabelText("Папка на Яндекс Диске")).toHaveValue(
      "RailTech-backups/prod",
    );

    type("Адрес почты Яндекс 360", "backup", form);
    type("Пароль приложения «Файлы»", APP_PASSWORD, form);
    submitPassword(form);
    press(form, "Сохранить и проверить");
    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "Логин — это адрес почты Яндекс 360",
    );
    expect(within(form).getByLabelText("Адрес почты Яндекс 360")).toHaveAttribute(
      "aria-invalid",
      "true",
    );

    type("Адрес почты Яндекс 360", "backup@demo.example", form);
    press(form, "Сохранить и проверить");
    expect(await within(section).findByText("backup@demo.example")).toBeVisible();
    expect(within(section).getByText("RailTech-backups/prod")).toBeVisible();
    expect(
      within(section).getByText(/Доступ есть: папка «RailTech-backups\/prod» на Яндекс Диске/),
    ).toBeVisible();
    expect(within(section).getByText(/Копия на Яндекс Диске обновлена/)).toBeVisible();
    expect(document.body.textContent).not.toContain(APP_PASSWORD);
    expect(document.body.textContent).not.toContain(APP_PASSWORD.slice(-4));
  });

  it("обычный пароль вместо пароля приложения — причина словами", async () => {
    const side = await openPanel("storage");
    const section = await offsiteSection(side);
    fireEvent.click(await within(section).findByRole("button", { name: "Настроить" }));
    const form = within(section).getByRole("form", { name: "Подключение внешней копии" });
    type("Адрес почты Яндекс 360", "backup@demo.example", form);
    type("Пароль приложения «Файлы»", "Account-Pass-0", form);
    submitPassword(form);
    press(form, "Сохранить и проверить");
    expect(
      await within(section).findByText(/Похоже, введён обычный пароль аккаунта/),
    ).toBeVisible();
  });

  it("Google Drive: предупреждение про Workspace, ключ и папка — без сервера, ключ не показывается", async () => {
    const side = await openPanel("storage");
    const section = await offsiteSection(side);
    fireEvent.click(await within(section).findByRole("button", { name: "Настроить" }));
    const form = within(section).getByRole("form", { name: "Подключение внешней копии" });
    fireEvent.click(
      within(form).getByRole("radio", { name: "Google Drive (общий диск Workspace)" }),
    );
    expect(
      within(form).getByText("Нужен общий диск Google Workspace. Личный Google Drive не подходит."),
    ).toBeVisible();
    const steps = within(form).getByRole("list", { name: /Подготовка в Google/ });
    expect(within(steps).getByRole("link", { name: "Google Drive API" })).toHaveAttribute(
      "href",
      "https://console.cloud.google.com/apis/library/drive.googleapis.com",
    );
    const input = within(form).getByLabelText("Ключ сервисного аккаунта (файл JSON)");
    fireEvent.change(input, { target: { files: [keyFile('{"type": "authorized_user"}')] } });
    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "Это не ключ сервисного аккаунта Google",
    );
    const evil = JSON.stringify({ ...JSON.parse(KEY), token_uri: "https://evil.example/token" });
    fireEvent.change(input, { target: { files: [keyFile(evil)] } });
    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "чужой адрес выдачи токенов (token_uri)",
    );
    fireEvent.change(input, { target: { files: [keyFile(KEY)] } });
    expect(
      await within(form).findByText(
        "Выбран rt-backups-1a2b.json: сервисный аккаунт rt-offsite-backup@rt-backups.iam.gserviceaccount.com.",
      ),
    ).toBeVisible();
    type(
      "ID папки общего диска",
      "https://drive.google.com/drive/folders/0AbCdEfGhIjKlMnOpQrStUvWxYz?usp=sharing",
      form,
    );
    submitPassword(form);
    press(form, "Сохранить и проверить");

    expect(await within(section).findByText("0AbCdEfGhIjKlMnOpQrStUvWxYz")).toBeVisible();
    expect(within(section).getByText("•••• 1a2b")).toBeVisible();
    expect(
      within(section).getByText(/Доступ есть: папка «rt-platform-offsite» на общем диске/),
    ).toBeVisible();
    expect(
      within(section).getByText(
        "Нужен общий диск Google Workspace. Личный Google Drive не подходит.",
      ),
    ).toBeVisible();
    expect(document.body.textContent).not.toContain("SECRET-BODY");

    press(section, "Проверить");
    await waitFor(() => {
      expect(within(section).getAllByRole("status").length).toBeGreaterThan(0);
    });
  });

  it("читатель фундамента видит состояние, но не настраивает и не проверяет", async () => {
    const side = await (seedSystemReader(), openPanel("storage", READER));
    const section = await offsiteSection(side);
    expect(await within(section).findByText("Логин Яндекс 360")).toBeVisible();
    expect(within(section).queryByRole("button", { name: "Настроить" })).toBeNull();
    expect(within(section).queryByRole("button", { name: "Проверить" })).toBeNull();
  });
});

describe("карточка «Состояние системы»", () => {
  it("компоненты в порядке «сбой, предупреждение, норма», у каждого слово статуса", async () => {
    const side = await openPanel("system");
    const list = await within(side).findByRole("list", { name: "Состояние системы" });
    const titles = within(list)
      .getAllByRole("listitem")
      .map((row) => within(row).getByText(/.+/, { selector: ".pf-int-item-title" }).textContent);
    expect(titles[0]).toBe("Очередь задач");
    expect(within(list).getAllByText("Работает")).toHaveLength(5);
    expect(within(list).getByText("Внимание")).toBeVisible();
  });

  it("ниже — версия Платформы и сервисы BFF, CRM, ERP, EDS с версией, если health её сообщает (W-REL)", async () => {
    const side = await openPanel("system");
    expect(await within(side).findByText("Платформа 2026.10.28 · 1a2b3c4")).toBeVisible();
    const services = within(side).getByRole("list", { name: "Сервисы" });
    expect(within(services).getByText("Платформа")).toBeVisible();
    expect(within(services).getByText("версия 0.1.0")).toBeVisible();
    expect(within(services).getAllByText("версию не сообщает")).toHaveLength(2);
  });
});
