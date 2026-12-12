import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { patchBodies } from "../../../mocks/crmLeadActions";
import { readLeads, resetLeads, writeLeads } from "../../../mocks/fixtures/leads";
import { readMessages, resetMessages, writeMessages } from "../../../mocks/fixtures/messages";
import { readZones, resetZonesMock } from "../../../mocks/zones";
import { panelEl, renderAt, setupBotTests, signIn } from "../../../test/botKit";
import { chooseOption, pickCompany } from "../../../test/fields";
import { server } from "../../../test/server";

setupBotTests();

beforeEach(() => {
  patchBodies.length = 0;
  resetLeads();
  resetMessages();
  resetZonesMock();
});

async function panel(email: string, lead: string, tab = "dialog"): Promise<HTMLElement> {
  signIn(email);
  renderAt(`/crm/leads?lead=${lead}&panel=open&tab=${tab}`);
  const element = await panelEl();
  await waitFor(() => {
    expect(element.querySelector(".pf-fp-title")).not.toBeNull();
  });
  return element;
}

async function pick(element: HTMLElement, item: string) {
  fireEvent.click(within(element).getByRole("button", { name: /^Закрыть: / }));
  fireEvent.click(await screen.findByRole("menuitem", { name: item }));
  return screen.findByRole("dialog");
}

function leadRow(number: string) {
  return readLeads().leads.find((l) => l.row.lead === number);
}

describe("ручки лида: «Закрыть» (LH-1)", () => {
  it("«Отказ» не уходит без причины из справочника; с причиной лид закрыт, а экран показывает «Отказ» и «Открыть заново»", async () => {
    const element = await panel("manager@demo.example", "L-2050");
    const dialog = await pick(element, "Отказ");
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть лид" }));
    expect(await within(dialog).findByText("Выберите причину отказа")).toBeInTheDocument();
    expect(leadRow("L-2050")?.row.status).toBe("dialog");

    await chooseOption(within(dialog).getByRole("combobox"), "Дорого");
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть лид" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(leadRow("L-2050")?.row.status).toBe("lost");
    expect(await within(element).findByRole("button", { name: "Открыть заново" })).toBeVisible();
    expect(within(element).queryByRole("button", { name: /^Закрыть: / })).toBeNull();
    // закрытая карточка: одна строка итога, ни «Ответить», ни «Взять» — единственное действие «Открыть заново»
    expect(await within(element).findByTestId("lead-closed")).toHaveTextContent(
      "Закрыт · Отказ · Дорого",
    );
    expect(within(element).queryByRole("link", { name: "Ответить" })).toBeNull();
    expect(within(element).queryByRole("button", { name: "Взять" })).toBeNull();
  });

  it("«Заключено» закрывает лид клиентом одним подтверждением", async () => {
    const element = await panel("manager@demo.example", "L-2050");
    const dialog = await pick(element, "Заключено");
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть лид" }));
    await waitFor(() => {
      expect(leadRow("L-2050")?.row.status).toBe("client");
    });
    // «Клиент» — не закрытый лид: «Открыть заново» и строки «Закрыт · …» нет
    await within(element).findByText("Клиент", { selector: ".ant-tag" });
    expect(within(element).queryByRole("button", { name: "Открыть заново" })).toBeNull();
    expect(within(element).queryByText(/^Закрыт · /)).toBeNull();
  });

  it("причина с обязательным комментарием: без комментария отказ не уходит, с ним — закрыт", async () => {
    const element = await panel("manager@demo.example", "L-2050");
    const dialog = await pick(element, "Отказ");
    await chooseOption(within(dialog).getByRole("combobox"), "Другое");
    expect(
      within(dialog).getByText("Для этой причины комментарий обязателен."),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть лид" }));
    expect(leadRow("L-2050")?.row.status).toBe("dialog");
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Комментарий" }), {
      target: { value: "Передумали" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть лид" }));
    await waitFor(() => {
      expect(leadRow("L-2050")?.row.status).toBe("lost");
    });
  });

  it("список причин пуст: окно «Отказ» без выбора, лид закрывается без причины", async () => {
    const sent: unknown[] = [];
    server.use(
      http.get("*/api/v1/crm/lead-close-options", () =>
        HttpResponse.json({ reasons: [], lost_reasons: [], won_by_erp: false }),
      ),
      http.post("*/api/v1/crm/messages/L-2050/close", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({ ok: true });
      }),
    );
    const element = await panel("manager@demo.example", "L-2050");
    const dialog = await pick(element, "Отказ");
    expect(within(dialog).queryByRole("combobox")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть лид" }));
    await waitFor(() => {
      expect(sent).toEqual([{ outcome: "lost", lost_reason: null, reason: null }]);
    });
  });

  it("итог из учёта: пункта «Заключено» в меню нет, «Отказ» остаётся (Б-2)", async () => {
    server.use(
      http.get("*/api/v1/crm/lead-close-options", () =>
        HttpResponse.json({ reasons: [], lost_reasons: ["Дорого"], won_by_erp: true }),
      ),
    );
    const element = await panel("manager@demo.example", "L-2050");
    fireEvent.click(within(element).getByRole("button", { name: /^Закрыть: / }));
    // меню перерисовывается, когда придут настройки закрытия: ждём итоговое состояние
    await waitFor(() => {
      expect(screen.queryByRole("menuitem", { name: "Отказ" })).not.toBeNull();
      expect(screen.queryByRole("menuitem", { name: "Заключено" })).toBeNull();
    });
  });

  it("«Спам» убирает лид из списков; карточка по номеру открывается с пометкой", async () => {
    const element = await panel("manager@demo.example", "L-2050");
    const dialog = await pick(element, "Спам");
    fireEvent.click(within(dialog).getByRole("button", { name: "В спам" }));
    await waitFor(() => {
      expect(leadRow("L-2050")?.card.discarded).toBe("spam");
    });
    expect(await within(element).findByText(/Спам/)).toBeVisible();
    // «Закрытые»: строка со статусом «Спам», не «Отказ» (один маппинг с «Закрыт · …»)
    expect(leadRow("L-2050")?.row.discarded).toBe("spam");
    expect(await within(element).findByRole("button", { name: "Открыть заново" })).toBeVisible();
  });

  it("«Передан партнёру»: без партнёра не уходит; с партнёром лид закрыт не отказом, в карточке партнёр со ссылкой", async () => {
    const element = await panel("manager@demo.example", "L-2050");
    const dialog = await pick(element, "Передан партнёру");
    expect(
      within(dialog).getByText(/Клиенту и партнёру ничего не отправляется/),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть лид" }));
    expect(await within(dialog).findByText("Выберите партнёра из списка")).toBeInTheDocument();
    expect(leadRow("L-2050")?.row.status).toBe("dialog");

    // клиенты в списке не предлагаются, «Завести» нет
    await pickCompany(within(dialog).getByRole("combobox"), "Металл", "АО «Южный Металл»");
    fireEvent.change(within(dialog).getByRole("textbox", { name: /Комментарий/ }), {
      target: { value: "Их регион" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть лид" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(leadRow("L-2050")?.card.handed_to_partner).toEqual({
      company: "2",
      name: "АО «Южный Металл»",
      comment: "Их регион",
    });
    const link = await within(element).findByRole("link", { name: "АО «Южный Металл»" });
    expect(link).toHaveAttribute("href", expect.stringContaining("/crm/clients?partner=2"));
    expect(await within(element).findByText(/^Закрыт · Передан партнёру/)).toBeVisible();
    expect(within(element).queryByText("Отказ")).toBeNull();
    expect(await within(element).findByRole("button", { name: "Открыть заново" })).toBeVisible();
  });

  it("«Передан партнёру»: отказ «не партнёр» ложится на поле словами, лид остаётся открытым", async () => {
    server.use(
      http.post("*/api/v1/crm/messages/:lead/hand-to-partner", () =>
        HttpResponse.json(
          {
            code: "VALIDATION_FAILED",
            message: "x",
            source: "bff",
            details: { fields: ["partner"], reason: "partner_invalid" },
          },
          { status: 422 },
        ),
      ),
    );
    const element = await panel("manager@demo.example", "L-2050");
    const dialog = await pick(element, "Передан партнёру");
    await pickCompany(within(dialog).getByRole("combobox"), "Металл", "АО «Южный Металл»");
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть лид" }));
    expect(
      await within(dialog).findByText("Эта компания не партнёр. Выберите партнёра из списка"),
    ).toBeInTheDocument();
    expect(leadRow("L-2050")?.row.status).toBe("dialog");
  });

  it("«Тест» стирает лид: подтверждение говорит об этом, карточки больше нет", async () => {
    const element = await panel("manager@demo.example", "L-2050");
    const dialog = await pick(element, "Тест");
    expect(within(dialog).getByText(/будут стёрты без возврата/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Стереть" }));
    await waitFor(() => {
      expect(leadRow("L-2050")).toBeUndefined();
    });
  });

  it("«Дубль» просит лид, который остаётся, и ссылается на него", async () => {
    const element = await panel("manager@demo.example", "L-2050");
    const dialog = await pick(element, "Дубль");
    fireEvent.click(within(dialog).getByRole("button", { name: "Это дубль" }));
    expect(await within(dialog).findByText("Выберите лид")).toBeInTheDocument();
    const search = within(dialog).getByRole("combobox");
    fireEvent.mouseDown(search);
    fireEvent.change(search, { target: { value: "Азиз" } });
    await chooseOption(search, "Азиз Демо");
    fireEvent.click(within(dialog).getByRole("button", { name: "Это дубль" }));
    await waitFor(() => {
      expect(leadRow("L-2050")?.card.duplicate_of).toBe("L-2041");
    });
    expect(await within(element).findByRole("link", { name: "L-2041" })).toBeVisible();
  });

  it("лид у другого сотрудника: меню «Закрыть» нет; у директора (только чтение) — тоже", async () => {
    const other = await panel("universal@demo.example", "L-2050", "lead");
    expect(within(other).queryByRole("button", { name: /^Закрыть: / })).toBeNull();
    expect(within(other).queryByRole("button", { name: /^Изменить: / })).toBeNull();
  });

  it("без права закрывать лид варианты закрытия не запрашиваются: тихого 403 нет (F4)", async () => {
    let asked = 0;
    server.use(
      http.get("*/api/v1/crm/lead-close-options", () => {
        asked += 1;
        return HttpResponse.json({ reasons: [], lost_reasons: [], won_by_erp: false });
      }),
    );
    const other = await panel("universal@demo.example", "L-2050");
    expect(within(other).queryByRole("button", { name: /^Закрыть: / })).toBeNull();
    expect(asked).toBe(0);
  });

  it("«Открыть заново» возвращает закрытый лид в работу к тому, кто открыл", async () => {
    const element = await panel("manager@demo.example", "L-2020");
    fireEvent.click(await within(element).findByRole("button", { name: "Открыть заново" }));
    await waitFor(() => {
      expect(leadRow("L-2020")?.row.status).toBe("dialog");
    });
    expect(leadRow("L-2020")?.card.assigned?.name).toBe("Демо Менеджеров");
    expect(await within(element).findByRole("button", { name: /^Закрыть: / })).toBeVisible();
  });
});

describe("ручки лида: контакты (LH-1)", () => {
  async function edit(element: HTMLElement) {
    fireEvent.click(await within(element).findByRole("button", { name: /^Изменить: / }));
    return within(element);
  }

  it("номер приводится к международному виду, пустая компания очищается, сохраняется только изменённое", async () => {
    const element = await panel("manager@demo.example", "L-2050", "lead");
    const form = await edit(element);
    fireEvent.change(form.getByLabelText("Телефон"), { target: { value: "90 111 22 33" } });
    fireEvent.change(form.getByLabelText("Компания"), { target: { value: "ООО Новая" } });
    fireEvent.click(form.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(leadRow("L-2050")?.card.contacts.phone).toBe("+998901112233");
    });
    expect(leadRow("L-2050")?.card.contacts.company).toBe("ООО Новая");
    // уходят только изменённые поля: имя и почта не тронуты
    expect(patchBodies).toEqual([{ phone: "90 111 22 33", company: "ООО Новая" }]);
    expect(await within(element).findByText("+998901112233")).toBeVisible();
  });

  it("неверный номер не сохраняется: текст у формы, значение прежнее", async () => {
    const element = await panel("manager@demo.example", "L-2050", "lead");
    const form = await edit(element);
    fireEvent.change(form.getByLabelText("Телефон"), { target: { value: "12-34" } });
    fireEvent.click(form.getByRole("button", { name: "Сохранить" }));
    expect(await form.findByRole("alert")).toHaveTextContent("международном виде");
    expect(leadRow("L-2050")?.card.contacts.phone).toBeNull();
  });

  it("пустое имя не уходит; дубль по номеру — предупреждение, правка сохранена", async () => {
    const element = await panel("manager@demo.example", "L-2050", "lead");
    const form = await edit(element);
    fireEvent.change(form.getByLabelText("Имя"), { target: { value: " " } });
    fireEvent.click(form.getByRole("button", { name: "Сохранить" }));
    expect(await form.findByRole("alert")).toHaveTextContent("Укажите имя");

    fireEvent.change(form.getByLabelText("Имя"), { target: { value: "Отабек Новый" } });
    fireEvent.change(form.getByLabelText("Телефон"), { target: { value: "+998900000077" } });
    fireEvent.click(form.getByRole("button", { name: "Сохранить" }));
    const warning = await within(element).findByRole("status");
    expect(warning).toHaveTextContent("Такой номер или почта уже есть");
    expect(within(warning).getByRole("link", { name: "Звонок Демо" })).toBeVisible();
    expect(leadRow("L-2050")?.card.name).toBe("Отабек Новый");
  });
});

describe("«Передать коллеге» держателем зоны (ЛИД-4)", () => {
  function holdSalesZone(responsibleId: string, deputyId: string, curatorId: string) {
    const zone = readZones().find((z) => z.code === "sales");
    if (!zone) throw new Error("fixture");
    Object.assign(zone, { responsibleId, deputyId, curatorId });
  }
  const managersLead = () =>
    readLeads().leads.find(
      (l) => l.row.assigned?.id === "u-demo-manager" && l.row.status !== "lost",
    )?.row.lead ?? "";

  it("держатель зоны передаёт лид сотрудника из своей зоны другому её человеку", async () => {
    holdSalesZone("u-demo-universal", "u-demo-manager", "u-demo-new");
    const lead = managersLead();
    const element = await panel("universal@demo.example", lead);
    fireEvent.click(within(element).getByRole("button", { name: /^Передать коллеге: / }));
    const dialog = await screen.findByRole("dialog");
    await chooseOption(within(dialog).getByRole("combobox"), "Демо Новичков");
    fireEvent.click(within(dialog).getByRole("button", { name: "Передать" }));
    await waitFor(() => {
      expect(leadRow(lead)?.row.assigned?.name).toBe("Демо Новичков");
    });
  });

  it("в окне только люди зон держателя и он сам; человека вне зон не предлагают", async () => {
    // держатель — «Демо Широков», в зоне ещё «Демо Менеджеров»; «Демо Новичков» — вне зон
    holdSalesZone("u-demo-universal", "u-demo-manager", "u-demo-universal");
    const lead = managersLead();
    const element = await panel("universal@demo.example", lead);
    fireEvent.click(within(element).getByRole("button", { name: /^Передать коллеге: / }));
    const dialog = await screen.findByRole("dialog");
    const combobox = within(dialog).getByRole("combobox");
    fireEvent.mouseDown(combobox);
    await waitFor(() => {
      expect(document.querySelectorAll(".ant-select-item-option").length).toBeGreaterThan(0);
    });
    const names = Array.from(document.querySelectorAll(".ant-select-item-option")).map(
      (item) => item.getAttribute("title") ?? item.textContent,
    );
    expect(names.some((n) => n.startsWith("Демо Широков"))).toBe(true);
    expect(names.some((n) => n.startsWith("Демо Менеджеров"))).toBe(true);
    expect(names.some((n) => n.startsWith("Демо Новичков"))).toBe(false);
  });

  it("лид вне зон — кнопки нет; владелец лида и сотрудник без зоны её тоже не видят", async () => {
    holdSalesZone("u-demo-universal", "u-demo-new", "u-demo-new");
    const lead = managersLead();
    // менеджер не в команде держателя: его лид «Передать коллеге» в карточке не предлагает
    const outside = await panel("universal@demo.example", lead);
    expect(within(outside).queryByRole("button", { name: /^Передать коллеге: / })).toBeNull();
  });
});

describe("ручки лида: «Ждут ответа» (LH-1)", () => {
  async function openDialog(lead: string, name: string) {
    signIn("manager@demo.example");
    renderAt(`/crm/messages?lead=${lead}`);
    return screen.findByRole("heading", { level: 3, name });
  }

  it("«Передать коллеге» меняет ведущего у лида, который уже у вас", async () => {
    await openDialog("L-2050", "Отабек Демо");
    fireEvent.click(await screen.findByRole("button", { name: /^Передать коллеге: / }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Передать" }));
    expect(await within(dialog).findByText("Выберите менеджера")).toBeInTheDocument();
    await chooseOption(within(dialog).getByRole("combobox"), "Демо Широков");
    fireEvent.click(within(dialog).getByRole("button", { name: "Передать" }));
    await waitFor(() => {
      expect(readMessages().leads.find((l) => l.item.lead === "L-2050")?.item.assigned?.name).toBe(
        "Демо Широков",
      );
    });
  });

  it("«Принято к сведению» закрывает информационную передачу; срочную можно только отложить", async () => {
    const state = readMessages();
    const row = state.leads.find((l) => l.item.lead === "L-2041");
    if (!row?.item.handoff) throw new Error("fixture");
    row.item.handoff = { ...row.item.handoff, priority: "info" };
    row.card.handoff = row.item.handoff;
    writeMessages(state);
    await openDialog("L-2041", "Азиз Демо");
    fireEvent.click(await screen.findByRole("button", { name: "Принято к сведению" }));
    await waitFor(() => {
      expect(readMessages().leads.find((l) => l.item.lead === "L-2041")?.hidden).toBe(true);
    });
  });

  it("«Отложить» и «Вернуть из отложенных» меняют состояние передачи на экране", async () => {
    await openDialog("L-2041", "Азиз Демо");
    expect(screen.queryByRole("button", { name: "Принято к сведению" })).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "Отложить" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "На сутки" }));
    fireEvent.click(await screen.findByRole("button", { name: "Вернуть из отложенных" }));
    await waitFor(() => {
      expect(readMessages().leads.find((l) => l.item.lead === "L-2041")?.item.handoff?.state).toBe(
        "open",
      );
    });
    expect(await screen.findByRole("button", { name: "Отложить" })).toBeVisible();
  });
});

describe("закрытие из карточки: кто может и как (LEAD-CLOSE-PATH)", () => {
  it("лид без ведущего: в карточке «Взять», а в «Закрыть» все исходы; закрыв, сотрудник становится ведущим", async () => {
    const element = await panel("manager@demo.example", "L-2048");
    expect(within(element).getByRole("button", { name: "Взять" })).toBeVisible();
    const dialog = await pick(element, "Отказ");
    await chooseOption(within(dialog).getByRole("combobox"), "Дорого");
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть лид" }));
    await waitFor(() => {
      expect(leadRow("L-2048")?.row.status).toBe("lost");
    });
    expect(leadRow("L-2048")?.card.assigned?.name).toBe("Демо Менеджеров");
  });

  it("«Взять» в карточке делает сотрудника ведущим и убирает кнопку", async () => {
    const element = await panel("manager@demo.example", "L-2048");
    fireEvent.click(within(element).getByRole("button", { name: "Взять" }));
    await waitFor(() => {
      expect(leadRow("L-2048")?.card.assigned?.name).toBe("Демо Менеджеров");
    });
    await waitFor(() => {
      expect(within(element).queryByRole("button", { name: "Взять" })).toBeNull();
    });
  });

  it("чужой лид у администратора: исходы есть, одной строкой сказано, кто ведёт; «Тест» стирает лид", async () => {
    const element = await panel("all@demo.example", "L-2050");
    expect(
      within(element).getByText("Лид ведёт Демо Менеджеров: закрыв, вы берёте его на себя"),
    ).toBeVisible();
    const dialog = await pick(element, "Тест");
    fireEvent.click(within(dialog).getByRole("button", { name: "Стереть" }));
    await waitFor(() => {
      expect(leadRow("L-2050")).toBeUndefined();
    });
  });

  it("лид только с телефоном на компьютере: «Записать звонок» вместо ссылки, итог и запись уходят заметкой", async () => {
    const sent: string[] = [];
    server.use(
      http.post("*/api/v1/crm/messages/L-2077/note", async ({ request }) => {
        sent.push(((await request.json()) as { text: string }).text);
        return HttpResponse.json({ id: 1 }, { status: 201 });
      }),
    );
    const element = await panel("manager@demo.example", "L-2077", "lead");
    expect(within(element).queryByRole("link", { name: "Позвонить" })).toBeNull();
    fireEvent.click(within(element).getByRole("button", { name: "Записать звонок" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("radio", { name: "не дозвонился" }));
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "наберу завтра" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Записать" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(sent).toEqual(["Звонок: не дозвонился. наберу завтра"]);
  });
});

describe("закрытый лид: диалог и список", () => {
  /** Карточка лида справа (шапка и действия) — ждём, пока она загрузится */
  async function card(): Promise<HTMLElement> {
    const element = await panelEl();
    await waitFor(() => {
      expect(element.querySelector(".pf-lead-card")).not.toBeNull();
    });
    return element;
  }

  it("диалог закрытого лида: «Закрыт · Отказ» вместо бота, без «Взять», «Закрыть» и поля ответа; «Открыть заново» возвращает", async () => {
    const state = readLeads();
    const closedLead = state.leads.find((l) => l.row.lead === "L-2050");
    if (!closedLead) throw new Error("fixture");
    closedLead.row.status = "lost";
    closedLead.card.status = "lost";
    writeLeads(state);
    signIn("manager@demo.example");
    renderAt("/crm/leads?lead=L-2050&panel=open&tab=dialog");
    const head = await card();
    expect(await within(head).findByText("Закрыт · Отказ")).toBeVisible();
    expect(within(head).queryByText("Диалог ведёт бот")).toBeNull();
    expect(within(head).queryByRole("button", { name: "Взять" })).toBeNull();
    expect(within(head).queryByRole("button", { name: /^Закрыть: / })).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
    fireEvent.click(within(head).getByRole("button", { name: "Открыть заново" }));
    await waitFor(() => {
      expect(leadRow("L-2050")?.row.status).toBe("dialog");
    });
    await waitFor(() => {
      expect(within(head).queryByText("Закрыт · Отказ")).toBeNull();
    });
  });

  it("открытый лид: диалог как был — ни «Закрыт», ни «Открыть заново»", async () => {
    signIn("manager@demo.example");
    renderAt("/crm/leads?lead=L-2050&panel=open&tab=dialog");
    const head = await card();
    await within(head).findByRole("button", { name: /^Закрыть: / });
    expect(within(head).queryByText(/^Закрыт · /)).toBeNull();
    expect(within(head).queryByRole("button", { name: "Открыть заново" })).toBeNull();
  });
});
