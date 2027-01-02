import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { readRoles, writeRoles } from "../../../mocks/fixtures/roles";
import { beforeEach, describe, expect, it } from "vitest";

import { resetMarks, setMark } from "../../../mocks/doNotWorkMarks";
import { LEAD_VIEWS } from "./views";
import { readZones, resetZonesMock } from "../../../mocks/zones";
import {
  LONG_LETTER,
  readLeads,
  resetLeads,
  writeLeads,
  MOCK_MANAGER_ID,
} from "../../../mocks/fixtures/leads";
import { resetMessages } from "../../../mocks/fixtures/messages";
import { panelEl, renderAt, setupBotTests, signIn } from "../../../test/botKit";
import { server } from "../../../test/server";
import { setViewportWidth } from "../../../test/viewport";
import { MOCK_LEAD_FILE_DOWN_KEY } from "../../../mocks/crmLeads";

setupBotTests();

beforeEach(() => {
  resetLeads();
  resetMessages();
  resetMarks();
  resetZonesMock();
});

/** Зону «Продажи» держит ответственный; заместитель и куратор — её люди (ЛИД-4). */
function holdSalesZone(responsibleId: string, deputyId: string | null, curatorId: string | null) {
  const zone = readZones().find((z) => z.code === "sales");
  if (!zone) throw new Error("fixture");
  Object.assign(zone, { responsibleId, deputyId, curatorId });
}

async function open(email: string, path = "/crm/leads") {
  signIn(email);
  const view = renderAt(path);
  expect(await screen.findByRole("heading", { level: 1, name: "Лиды" })).toBeVisible();
  return view;
}

function table(): HTMLElement {
  return screen.getByRole("table", { name: "Лиды" });
}

function names(): string[] {
  return within(table())
    .getAllByRole("link", { name: /^Открыть карточку/ })
    .map((a) => a.textContent);
}

describe("Клиенты · Лиды (D1-2b)", () => {
  it("«Создать · Лид» второй раз при открытой форме начинает её заново (Б-6)", async () => {
    const { router } = await open("manager@demo.example", "/crm/leads?new=1&panel=open&tab=card");
    const name = await screen.findByLabelText("Имя");
    fireEvent.change(name, { target: { value: "Иван Звонивший" } });
    expect(screen.getByLabelText("Имя")).toHaveValue("Иван Звонивший");
    // боковое окно меняет адрес без метки «Создать» — введённое остаётся
    await router.navigate("/crm/leads?new=1&panel=open&tab=card", { replace: true });
    expect(screen.getByLabelText("Имя")).toHaveValue("Иван Звонивший");
    // выбор пункта «Создать» — метка `fresh` — форма новая
    await router.navigate("/crm/leads?new=1&panel=open&tab=card", { state: { fresh: 1 } });
    await waitFor(() => {
      expect(screen.getByLabelText("Имя")).toHaveValue("");
    });
  });

  it("«Создать · Лид» с файлом клиента: лид создан, файл уходит к нему, карточка открывается (ЛИД-ФАЙЛ-1)", async () => {
    const { router } = await open("manager@demo.example", "/crm/leads?new=1&panel=open&tab=card");
    fireEvent.change(await screen.findByLabelText("Имя"), { target: { value: "Файл Клиентов" } });
    fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "+998 90 555 01 01" } });
    const sent: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST" && /\/crm\/leads(\/[^/]+\/files)?$/.test(request.url))
        sent.push(new URL(request.url).pathname);
    });
    fireEvent.change(screen.getByLabelText("Файл клиента"), {
      target: { files: [new File(["%PDF"], "запрос.pdf", { type: "application/pdf" })] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Создать лид" }));
    await waitFor(() => {
      expect(router.state.location.search).toContain("lead=L-");
    });
    expect(sent).toHaveLength(2);
    expect(sent[0]).toMatch(/\/crm\/leads$/);
    expect(sent[1]).toMatch(/\/crm\/leads\/L-\d+\/files$/);
    server.events.removeAllListeners();
  });

  it("файл не принят CRM: лид остаётся, форма говорит об этом и повторяет только файл", async () => {
    window.localStorage.setItem(MOCK_LEAD_FILE_DOWN_KEY, "1");
    await open("manager@demo.example", "/crm/leads?new=1&panel=open&tab=card");
    fireEvent.change(await screen.findByLabelText("Имя"), { target: { value: "Файл Сбойный" } });
    fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "+998 90 555 02 02" } });
    fireEvent.change(screen.getByLabelText("Файл клиента"), {
      target: { files: [new File(["%PDF"], "запрос.pdf", { type: "application/pdf" })] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Создать лид" }));
    expect(await screen.findByText(/Лид создан, но файл не приложился/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Открыть лид" })).toBeVisible();
    // повтор — только файл: второй лид не заводится (дубль по телефону вернул бы 409)
    window.localStorage.removeItem(MOCK_LEAD_FILE_DOWN_KEY);
    fireEvent.click(await screen.findByRole("button", { name: /Приложить ещё раз/ }));
    await waitFor(() => {
      expect(screen.queryByText(/Лид создан, но файл не приложился/)).toBeNull();
    });
    expect(screen.queryByText("Лид с этим контактом уже есть:")).toBeNull();
  });

  it("в строке рядом с именем — компания, а не «клиент» (КОНТР-1а)", async () => {
    await open("manager@demo.example", "/crm/leads?view=all");
    await screen.findByRole("table", { name: "Лиды" });
    expect(within(table()).getByText("(ООО Ровно-Сервис Демо)")).toBeVisible();
  });

  it("один ряд видов с числами: по умолчанию «Ждут ответа», число вида равно длине его списка (ЛИД-2)", async () => {
    const { router } = await open("manager@demo.example");
    // вторых вкладок («Все / Новые / В диалоге…») больше нет
    expect(screen.queryByRole("tab", { name: "Просят КП" })).toBeNull();
    expect(screen.getAllByRole("tablist")).toHaveLength(1);
    expect(
      await screen.findByRole("tab", { selected: true, name: /^Ждут ответа \d+$/ }),
    ).toBeVisible();

    // «Команда» — только у держателя зоны (ЛИД-4): у менеджера без зоны её нет
    for (const view of LEAD_VIEWS.filter((v) => v !== "team")) {
      await router.navigate(`/crm/leads?view=${view}`, { replace: true });
      const tab = await screen.findByRole("tab", { selected: true, name: /\d+$/ });
      const count = Number(/(\d+)$/.exec(tab.textContent)?.[1]);
      await waitFor(() => {
        const rows = screen.queryByRole("table", { name: "Лиды" }) ? names() : [];
        expect(rows).toHaveLength(count);
      });
    }
  });

  it("«Команда» — у держателя зоны: лиды людей его зон, число равно длине списка; без зоны вида нет (ЛИД-4)", async () => {
    holdSalesZone("u-demo-universal", "u-demo-manager", null);
    const { router } = await open("universal@demo.example", "/crm/leads?view=team");
    const tab = await screen.findByRole("tab", { selected: true, name: /^Команда \d+$/ });
    const count = Number(/(\d+)$/.exec(tab.textContent)?.[1]);
    await waitFor(() => {
      expect(names().sort()).toEqual(["ООО «Пример-Снаб»", "Отабек Демо", "Шахноза Демо"]);
    });
    expect(names()).toHaveLength(count);
    // у каждой строки видно, кто ведёт: колонка «Ведёт»
    expect(within(table()).getAllByText("Демо Менеджеров").length).toBeGreaterThan(0);
    await router.navigate("/crm/leads?view=waiting", { replace: true });
    expect(await screen.findByRole("tab", { name: /^Команда \d+$/ })).toBeVisible();
  });

  it("без зоны «Команды» нет, а адрес с ней открывает «Ждут ответа» (ЛИД-4)", async () => {
    // зона есть, но сотрудник в ней лишь куратор: держит её другой
    holdSalesZone("u-demo-manager", null, "u-demo-universal");
    await open("universal@demo.example", "/crm/leads?view=team");
    expect(
      await screen.findByRole("tab", { selected: true, name: /^Ждут ответа \d+$/ }),
    ).toBeVisible();
    expect(screen.queryByRole("tab", { name: /^Команда/ })).toBeNull();
  });

  it("«Просроченные» — только лиды с истёкшим сроком, «Закрытые» — отказы, «Мои» — свои", async () => {
    const { router } = await open("manager@demo.example", "/crm/leads?view=overdue");
    await waitFor(() => {
      expect(names()).toEqual(["Ждёт ответа Демо"]);
    });
    expect(within(table()).getByText("Срок ответа прошёл")).toBeVisible();
    // «Ждёт» красным у просроченного
    expect(within(table()).getByText(/\d+ (мин|ч|д)/)).toHaveAttribute("data-late", "true");

    await router.navigate("/crm/leads?view=closed", { replace: true });
    await waitFor(() => {
      expect(names()).toEqual(["Отказ Демо"]);
    });

    await router.navigate("/crm/leads?view=mine", { replace: true });
    await waitFor(() => {
      expect(names().sort()).toEqual(["ООО «Пример-Снаб»", "Отабек Демо", "Шахноза Демо"]);
    });
  });

  it("фильтры «Статус», «Канал» и «Ведёт» сужают тот же список (адрес хранит выбор)", async () => {
    const { router } = await open("manager@demo.example", "/crm/leads?view=all");
    await screen.findByRole("table", { name: "Лиды" });
    expect(names()).toContain("Азиз Демо");

    await router.navigate("/crm/leads?view=all&status=wants_quote", { replace: true });
    await waitFor(() => {
      expect(names().sort()).toEqual(["Азиз Демо", "Шахноза Демо"]);
    });
    await router.navigate("/crm/leads?view=all&status=wants_quote&owner=me", { replace: true });
    await waitFor(() => {
      expect(names()).toEqual(["Шахноза Демо"]);
    });
    await router.navigate("/crm/leads?view=all&owner=none", { replace: true });
    await waitFor(() => {
      expect(names()).not.toContain("Шахноза Демо");
      expect(names()).toContain("Азиз Демо");
    });
    expect(screen.getByLabelText("Ведёт")).toBeInTheDocument();
    expect(screen.getByLabelText("Статус")).toBeInTheDocument();
  });

  it("выбор вида пишет его в адрес, «Ждут ответа» — без параметра; смена вида закрывает карточку", async () => {
    const { router } = await open(
      "manager@demo.example",
      "/crm/leads?lead=L-2041&panel=open&tab=card",
    );
    fireEvent.click(await screen.findByRole("tab", { name: /^Все \d+$/ }));
    await waitFor(() => {
      expect(router.state.location.search).toBe("?view=all");
    });
    fireEvent.click(screen.getByRole("tab", { name: /^Ждут ответа \d+$/ }));
    await waitFor(() => {
      expect(router.state.location.search).toBe("");
    });
  });

  it("смена вида — прежние строки на месте с признаком загрузки, без скелетона (UX-1c, S8)", async () => {
    await open("manager@demo.example", "/crm/leads?view=all");
    const before = await screen.findByRole("table", { name: "Лиды" });
    const blockBefore = before.closest(".pf-data-block");
    fireEvent.click(screen.getByRole("tab", { name: /^Мои \d+$/ }));
    // Та же таблица (не размонтирована), прежние строки, блок помечен «идёт загрузка»
    expect(table()).toBe(before);
    expect(names()).toContain("Азиз Демо");
    expect(before.closest("[aria-busy]")).toHaveAttribute("aria-busy", "true");
    expect(document.querySelector("[data-pf-skeleton]")).toBeNull();
    await waitFor(() => {
      expect(names().sort()).toEqual(["ООО «Пример-Снаб»", "Отабек Демо", "Шахноза Демо"]);
    });
    // С новыми данными таблица строится заново, блок тот же и без признака загрузки
    const block = table().closest(".pf-data-block");
    expect(block).toBe(blockBefore);
    expect(block).not.toHaveAttribute("aria-busy");
    // Одна панель списка под рядом видов, связанная с выбранным видом
    expect(document.getElementById("pf-leads-views-body")).toHaveAttribute(
      "aria-labelledby",
      screen.getByRole("tab", { name: /^Мои \d+$/ }).id,
    );
  });

  it("клик по строке открывает карточку справа, ссылки и кнопки строки работают как раньше", async () => {
    const { router } = await open("manager@demo.example", "/crm/leads?view=all");
    const row = (await screen.findByRole("link", { name: "Открыть карточку Азиз Демо" })).closest(
      "tr",
    ) as HTMLElement;
    fireEvent.click(row);
    await waitFor(() => {
      expect(router.state.location.search).toContain("lead=L-2041");
    });
  });

  it("без раздела «Клиенты» ссылки «Карточка клиента» в строках нет (G4)", async () => {
    // роль «Лиды + Органайзер»: лиды есть, раздела «Клиенты» нет
    writeRoles(
      readRoles().map((role) => {
        if (role.code !== "tpl:REGISTRAR") return role;
        const access = Object.fromEntries(
          Object.entries(role.access).filter(([resource]) => resource !== "crm.clients"),
        );
        return { ...role, access };
      }),
    );
    await open("registrar@demo.example", "/crm/leads?view=all");
    await screen.findByRole("table", { name: "Лиды" });
    expect(screen.queryByRole("link", { name: /^Карточка клиента / })).toBeNull();
  });

  it("канал — из адреса: только лиды с сайта", async () => {
    await open("manager@demo.example", "/crm/leads?view=all&channel=web");
    await waitFor(() => {
      expect(names()).toEqual(["Алишер Звонков", "Шахноза Демо"]);
    });
  });

  it("действие строки по статусу: «Создать заявку» у «Просит КП», «Взять» у открытой передачи, карточка у клиента", async () => {
    const { router } = await open("manager@demo.example", "/crm/leads?view=all");
    await screen.findByRole("table", { name: "Лиды" });
    expect(screen.getByRole("link", { name: "Создать заявку для Азиз Демо" })).toBeVisible();
    expect(screen.getByRole("link", { name: "Карточка клиента Бобур Снабженцев" })).toHaveAttribute(
      "href",
      "/crm/clients/3?panel=open&tab=card",
    );
    expect(
      screen.getByRole("link", { name: "Ответить Отабек Демо в «Ждут ответа»" }),
    ).toHaveAttribute("href", "/crm/leads?view=all&lead=L-2050&panel=open&tab=dialog");
    // В отказе одно действие — «Открыть заново», без «Ответить»
    await router.navigate("/crm/leads?view=closed", { replace: true });
    await screen.findByRole("link", { name: "Открыть карточку Отказ Демо" });
    const lost = within(table()).getByRole("link", { name: "Открыть карточку Отказ Демо" });
    const lostRow = within(lost.closest("tr") as HTMLElement);
    expect(lostRow.getByRole("button", { name: "Открыть заново" })).toBeVisible();
    expect(lostRow.queryByRole("link", { name: /^Ответить/ })).toBeNull();

    await router.navigate("/crm/leads", { replace: true });
    fireEvent.click(await screen.findByRole("button", { name: "Взять Ждёт ответа Демо" }));
    await waitFor(() => {
      expect(router.state.location.search).toBe("?lead=L-2060&panel=open&tab=dialog");
    });
  });

  it("клик по имени — карточка лида в боковом окне: контакты, согласие, факты, сообщения", async () => {
    await open("manager@demo.example", "/crm/leads?lead=L-2041&panel=open&tab=card");
    const panel = await panelEl();
    expect(await within(panel).findByRole("heading", { name: "Азиз Демо" })).toBeVisible();
    expect(within(panel).getByText("@aziz_demo")).toBeVisible();
    expect(within(panel).getByText(/дано в боте/)).toBeVisible();
    // СЦ-7 (N5): запрос — тот же текст, что в сообщении лида; второй раз не печатается
    expect(within(panel).getAllByText("Насосы Н65, 40 т")).toHaveLength(1);
    expect(within(panel).getByRole("link", { name: "Создать заявку" })).toHaveAttribute(
      "href",
      "/crm/leads?lead=L-2041&create=1&panel=open&tab=dialog",
    );
  });

  it("Х-8: у клиента лида отметка «Не работать» — в карточке лида полоса с причиной", async () => {
    setMark("1003", "ООО Ровно-Сервис Демо", {
      reason: "Спор по оплате",
      set_by: "Менеджер Демо",
      set_at: "2026-11-23T09:30:00Z",
      until: null,
    });
    await open("manager@demo.example", "/crm/leads?lead=L-2033&panel=open&tab=card");
    const panel = await panelEl();
    expect(await within(panel).findByText("С компанией не работаем: Спор по оплате")).toBeVisible();
  });

  it("карточка лида: «Что известно от бота» только у лида из бота, у звонка — нейтрально; согласие по каналу (СЦ-6)", async () => {
    await open("manager@demo.example", "/crm/leads?lead=L-2077&panel=open&tab=card");
    const panel = await panelEl();
    expect(await within(panel).findByRole("heading", { name: "Звонок Демо" })).toBeVisible();
    expect(within(panel).getByRole("heading", { name: "Что известно" })).toBeVisible();
    expect(within(panel).queryByRole("heading", { name: "Что известно от бота" })).toBeNull();
    expect(within(panel).getByText("нет — отметьте при создании заявки")).toBeVisible();
  });

  it("лид из письма: в карточке тема и «Открыть письмо», основание записано само, без текста письма", async () => {
    await open("manager@demo.example", "/crm/leads?lead=L-2091&panel=open&tab=card");
    const panel = await panelEl();
    expect(
      await within(panel).findByRole("heading", { name: "Письмо с темой Демо" }),
    ).toBeVisible();
    expect(within(panel).getAllByText(/Запрос КП на насосные агрегаты/).length).toBeGreaterThan(0);
    const link = within(panel).getByRole("link", { name: "Открыть письмо" });
    expect(link).toHaveAttribute("href", "/eds/mail/18");
    expect(within(panel).queryByText("нет — отметьте при создании заявки")).toBeNull();
    expect(within(panel).getByText(/отмечено сотрудником/)).toBeVisible();
  });

  it("CH-1: лид только с телефоном на узком экране — в карточке «Позвонить» и «Открыть переписку» вместо «Ответить»", async () => {
    setViewportWidth(1440, 390); // каркас рабочий, а `(max-width: 600px)` — телефонный
    await open("manager@demo.example", "/crm/leads?lead=L-2077&panel=open&tab=card");
    const panel = await panelEl();
    expect(await within(panel).findByRole("heading", { name: "Звонок Демо" })).toBeVisible();
    expect(within(panel).getByRole("link", { name: "Позвонить" })).toHaveAttribute(
      "href",
      "tel:+998900000077",
    );
    expect(within(panel).queryByRole("button", { name: "Записать звонок" })).toBeNull();
    expect(within(panel).getByRole("button", { name: "Открыть переписку" })).toBeVisible();
    expect(within(panel).queryByRole("button", { name: "Ответить" })).toBeNull();
  });

  it("«Взять» в строке — то же правило, что в карточке: лид, переданный коллеге, — «Ответить», переданный мне — «Взять»", async () => {
    const state = readLeads();
    const handed = state.leads.find((l) => l.row.lead === "L-2060");
    if (!handed) throw new Error("нет лида L-2060");
    handed.row.assigned = { id: MOCK_MANAGER_ID, name: "Демо Менеджеров", initials: "ДМ" };
    writeLeads(state);
    // передача открыта и адресована менеджеру; другой сотрудник «Взять» не видит — сервер ответил бы 409 LEAD_TAKEN
    await open("universal@demo.example", "/crm/leads?view=all");
    await screen.findByRole("table", { name: "Лиды" });
    expect(screen.queryByRole("button", { name: "Взять Ждёт ответа Демо" })).toBeNull();
    expect(screen.getByRole("link", { name: /^Ответить Ждёт ответа Демо/ })).toBeVisible();
  });

  it("лид, переданный мне, — «Взять» в строке", async () => {
    const state = readLeads();
    const handed = state.leads.find((l) => l.row.lead === "L-2060");
    if (!handed) throw new Error("нет лида L-2060");
    handed.row.assigned = { id: MOCK_MANAGER_ID, name: "Демо Менеджеров", initials: "ДМ" };
    writeLeads(state);
    await open("manager@demo.example", "/crm/leads?view=all");
    await screen.findByRole("table", { name: "Лиды" });
    expect(screen.getByRole("button", { name: "Взять Ждёт ответа Демо" })).toBeVisible();
  });

  it("«Взять» в строке ничего не обещает клиенту: взятие ему не сообщается (OUT-TIMER-1)", async () => {
    await open("manager@demo.example", "/crm/leads?view=all");
    await screen.findByRole("table", { name: "Лиды" });
    expect(screen.getAllByRole("button", { name: /^Взять/ }).length).toBeGreaterThan(0);
    expect(screen.queryByText(/^Клиенту уйдёт/)).not.toBeInTheDocument();
  });

  it("директор: «Чужие лиды» — «Взять» в строках есть, как и ответил CRM (RESP-1)", async () => {
    await open("director@demo.example");
    await screen.findByRole("table", { name: "Лиды" });
    expect(screen.getAllByRole("button", { name: /^Взять/ }).length).toBeGreaterThan(0);
  });
});

describe("Лиды · «Ждёт» — один факт строки (LEADS-WAIT-1)", () => {
  /** Что показывает столбец «Ждёт» по каждому лиду вида: имя → текст. */
  async function waits(view: string): Promise<Map<string, string>> {
    await open("manager@demo.example", `/crm/leads?view=${view}`);
    await screen.findByRole("table", { name: "Лиды" });
    await waitFor(() => {
      expect(names().length).toBeGreaterThan(0);
    });
    const column = within(table())
      .getAllByRole("columnheader")
      .findIndex((h) => h.textContent.startsWith("Ждёт"));
    const result = new Map(
      within(table())
        .getAllByRole("row")
        .slice(1)
        .map((tr) => {
          const name = within(tr).getByRole("link", { name: /^Открыть карточку/ }).textContent;
          return [name, within(tr).getAllByRole("cell")[column]?.textContent ?? ""];
        }),
    );
    cleanup();
    return result;
  }

  it("одна и та же строка — одно значение в «Ждут ответа», «Без менеджера», «Все»; закрытые — прочерк", async () => {
    const waiting = await waits("waiting");
    const unassigned = await waits("unassigned");
    const all = await waits("all");
    for (const [name, value] of waiting) {
      expect(value).not.toBe("—");
      expect(all.get(name)).toBe(value);
    }
    const shared = [...unassigned.keys()].filter((name) => waiting.has(name));
    expect(shared.length).toBeGreaterThan(0);
    for (const name of shared) expect(unassigned.get(name)).toBe(waiting.get(name));
    for (const value of (await waits("closed")).values()) expect(value).toBe("—");
  });
});

describe("Лиды · длинный запрос из письма", () => {
  it("в таблице запрос — две строки (clamp), полный текст в подсказке, а не высокий блок", async () => {
    await open("manager@demo.example", "/crm/leads?view=all");
    await screen.findByRole("table", { name: "Лиды" });
    const row = within(table())
      .getByRole("link", { name: "Открыть карточку Письмо Демо" })
      .closest("tr");
    if (!row) throw new Error("нет строки");
    const cell = row.querySelector(".pf-crm-need-clamp");
    if (!cell) throw new Error("запрос не обёрнут в clamp");
    expect(cell.className).toContain("pf-crm-need-clamp");
    // переводы строк письма схлопнуты в пробелы, полный текст — в title
    expect(cell.getAttribute("title")).toBe(LONG_LETTER.replace(/\s+/g, " ").trim());
    expect(cell.getAttribute("title")).not.toContain("\n");
    expect(cell.getAttribute("title")).toContain("Отдел снабжения");
  });

  it("карточка лида показывает письмо целиком", async () => {
    await open("manager@demo.example", "/crm/leads?lead=L-2090&panel=open&tab=card");
    const panel = await panelEl();
    await within(panel).findByRole("heading", { name: "Письмо Демо" });
    expect(panel.textContent).toContain("Пункт 18");
    expect(panel.textContent).toContain("Отдел снабжения");
  });
});
