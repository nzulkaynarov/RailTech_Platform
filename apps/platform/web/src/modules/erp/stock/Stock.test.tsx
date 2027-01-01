import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import dayjs from "dayjs";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { companyToday } from "../../../shared/lib/dates";
import { patchOrderMock, seedDraftOrder } from "../../../mocks/erpStock";
import { buildMe, readSession } from "../../../mocks/mockSession";
import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";
import { chooseOption, fillDate, pickCompany, searchCompany } from "../../../test/fields";
import { panelEl } from "../../../test/panel";
import { confirmDialog } from "../../../test/confirmDialog";
import { server } from "../../../test/server";
import { listSettled } from "../../../test/settled";

setupCalcTests();

const FUTURE = `${String(new Date().getFullYear() + 1)}-01-15`;
const ORDER = `ЗП-${String(new Date().getFullYear())}-029`;
const ORDER_PATH = `/erp/stock/${encodeURIComponent(ORDER)}`;

/** Галочка (`StepSections`): в кружке svg, и шаг не помечен «нужно исправить» (там тоже svg). */
function tickOf(head: HTMLElement): boolean {
  return (
    head.querySelector(".pf-fstep-badge svg") !== null &&
    head.closest("li")?.getAttribute("data-invalid") === null
  );
}

async function openStock(email: string, view = "") {
  signIn(email);
  renderAt(`/erp/stock${view ? `?view=${view}` : ""}`);
  const heading = view === "orders" ? "Закупки" : "Склад";
  expect(await screen.findByRole("heading", { level: 1, name: heading })).toBeVisible();
}

async function rowOf(text: string): Promise<HTMLElement> {
  const cell = (await screen.findAllByText(text))[0];
  const tr = cell?.closest("tr");
  if (!tr) throw new Error(`нет строки ${text}`);
  return tr;
}

describe("Склад · принятый товар проекта (WAY-3)", () => {
  const hint = (canShip: boolean) => ({
    number: "ПР-2026-097",
    path: `/erp/stock?view=shipments&request=${encodeURIComponent("ПР-2026-097")}`,
    wait: "shipment" as const,
    can_ship: canShip,
    who: [{ name: "Демо Складов", position: "Кладовщик" }],
  });

  it.each([
    [{ reserved: "4", total: "10", unit: "шт" }, "в резерве только часть товара: 4 из 10 шт."],
    [{ reserved: "1", total: "3", unit: "" }, "только часть товара: позиций целиком — 1 из 3."],
  ])("в резерве часть товара — карточка называет, сколько из скольки (%o)", async (part, text) => {
    patchOrderMock(ORDER, { readyToShip: [{ ...hint(true), part }] });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    const note = await screen.findByTestId("order-ready-to-ship");
    expect(note).toHaveTextContent(text);
    expect(note).not.toHaveTextContent("принят и ждёт в резерве");
  });

  it.each([true, false])("карточка заказа говорит «пора отгружать», право: %s", async (canShip) => {
    patchOrderMock(ORDER, { readyToShip: [hint(canShip)] });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    const note = await screen.findByTestId("order-ready-to-ship");
    expect(note).toHaveTextContent("Пора отгружать");
    expect(note).toHaveTextContent("ПР-2026-097");
    if (canShip) {
      expect(within(note).getByRole("link", { name: "Отгрузить ПР-2026-097" })).toHaveAttribute(
        "href",
        hint(true).path,
      );
    } else {
      expect(within(note).queryByRole("link")).toBeNull();
      expect(note).toHaveTextContent("Это могут: Демо Складов");
      expect(note).not.toHaveTextContent("Кладовщик");
    }
  });

  it("счёт не выставлен: заголовок не обещает отгрузку, названо, кто выставляет, и дорога в проект", async () => {
    const path = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;
    patchOrderMock(ORDER, { readyToShip: [{ ...hint(false), wait: "invoice" as const, path }] });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    const note = await screen.findByTestId("order-ready-to-ship");
    expect(note).toHaveTextContent("Нужен счёт клиенту");
    expect(note).not.toHaveTextContent("Пора отгружать");
    expect(note).toHaveTextContent("Счёт выставляют: Демо Складов.");
    expect(within(note).getByRole("link", { name: "Открыть проект ПР-2026-097" })).toHaveAttribute(
      "href",
      path,
    );
  });

  it("договор не подписан: заголовок называет это, названо, кто отмечает подпись (WAY-ACCEPT-1)", async () => {
    const path = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;
    patchOrderMock(ORDER, { readyToShip: [{ ...hint(false), wait: "contract" as const, path }] });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    const note = await screen.findByTestId("order-ready-to-ship");
    expect(note).toHaveTextContent("Отгрузка — после подписания договора");
    expect(note).not.toHaveTextContent("Пора отгружать");
    expect(note).toHaveTextContent("Подписанным договор отмечают: Демо Складов.");
    expect(within(note).getByRole("link", { name: "Открыть проект ПР-2026-097" })).toHaveAttribute(
      "href",
      path,
    );
  });

  it("клиент не принял КП: проекта нет, дорога ведёт в заявку, а не в проект (WAY-ACCEPT-1)", async () => {
    const path = `/erp/calc/${encodeURIComponent("RQ-2026-197")}`;
    const early = { ...hint(false), number: "RQ-2026-197", wait: "quote" as const, path, who: [] };
    patchOrderMock(ORDER, { readyToShip: [early] });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    const note = await screen.findByTestId("order-ready-to-ship");
    expect(note).toHaveTextContent("Отгрузка — после принятия КП");
    expect(note).not.toHaveTextContent("Открыть проект");
    expect(within(note).getByRole("link", { name: "Открыть заявку RQ-2026-197" })).toHaveAttribute(
      "href",
      path,
    );
  });
});

describe("Склад · карточка заказа партнёру (ЕД-7)", () => {
  it("каждое сведение — один раз: поставщик в шапке, реквизиты в «Сведениях», журнал только в «Истории»", async () => {
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    expect(
      await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` }),
    ).toBeVisible();
    const side = await panelEl();
    // у карточки нет «Обсуждения», «Маршрута» и «Документов» — вкладок нет
    expect((await within(side).findAllByRole("tab")).map((tab) => tab.textContent)).toEqual([
      "Сведения",
      "История",
    ]);
    // поставщик назван один раз (шапка), почта — только в «Сведениях»
    expect(screen.getAllByText(/Вымышленная Сталь/)).toHaveLength(1);
    expect(within(side).getAllByText(/sales@steel\.example/).length).toBeGreaterThan(0);
    expect(screen.queryByRole("heading", { name: "Журнал заказа" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Реквизиты заказа" })).toBeNull();
    // журнал — в «Истории», в центре его копии нет
    expect(screen.queryByRole("list", { name: "Журнал заказа" })).toBeNull();
    fireEvent.click(within(side).getByRole("tab", { name: "История" }));
    expect(await within(side).findByRole("list", { name: "Журнал заказа" })).toBeVisible();
    expect(screen.getAllByRole("list", { name: "Журнал заказа" })).toHaveLength(1);
    // и при открытой «Истории» поставщик по-прежнему назван один раз: запись «Заказ создан» его не повторяет
    expect(screen.getAllByText(/Вымышленная Сталь/)).toHaveLength(1);
  });
});

describe("Склад · окно отправки заказа: как назвать партнёру (СНАБ-2)", () => {
  const line = (id: number, name: string) => ({
    id,
    productId: 41,
    name,
    article: "",
    unit: "компл.",
    quantity: 3,
    received: 0,
    unitPrice: "100.00",
    request: null,
    lineId: null,
    needsName: true,
  });

  async function openSend() {
    patchOrderMock(ORDER, {
      status: "draft",
      sentAt: null,
      sentTo: null,
      confirmedAt: null,
      expectedDate: FUTURE,
      lines: [line(290, "Контактор для щита заказчика"), line(291, "Кабель из слов клиента")],
    });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    fireEvent.click(await screen.findByRole("button", { name: "Отправить партнёру" }));
    return screen.findByRole("dialog");
  }

  it("строки без названия для партнёра — полями под заголовком; названия уходят вместе с адресом", async () => {
    const sent: unknown[] = [];
    server.use(
      http.post("*/api/v1/erp/stock/orders/:number/send", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({}, { status: 500 });
      }),
    );
    const dialog = await openSend();
    expect(
      within(dialog).getByRole("heading", { name: "Как назвать партнёру" }),
    ).toBeInTheDocument();
    const first = within(dialog).getByRole("textbox", { name: "Как назвать партнёру, строка 1" });
    expect(first).toHaveValue("");
    expect(within(dialog).getByText(/Контактор для щита заказчика/)).toBeInTheDocument();
    expect(
      within(dialog).getByRole("textbox", { name: "Как назвать партнёру, строка 2" }),
    ).toHaveValue("");
    expect(within(dialog).getByText(/Кабель из слов клиента/)).toBeInTheDocument();
    fireEvent.change(first, { target: { value: "Контактор КМ-25" } });
    fireEvent.change(
      within(dialog).getByRole("textbox", { name: "Как назвать партнёру, строка 2" }),
      { target: { value: "Кабель ВВГ 3х2,5" } },
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Отправить письмо" }));
    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]).toEqual({
      partner_names: [
        { line_id: "290", name: "Контактор КМ-25" },
        { line_id: "291", name: "Кабель ВВГ 3х2,5" },
      ],
    });
  });

  it("пустое название — отказ сервера подсвечивает поле на месте", async () => {
    const dialog = await openSend();
    const second = within(dialog).getByRole("textbox", { name: "Как назвать партнёру, строка 2" });
    fireEvent.change(
      within(dialog).getByRole("textbox", { name: "Как назвать партнёру, строка 1" }),
      { target: { value: "Контактор КМ-25" } },
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Отправить письмо" }));
    await waitFor(() => {
      expect(second).toHaveAttribute("aria-invalid", "true");
    });
    expect(within(dialog).getByText("Укажите, как назвать строки партнёру.")).toBeInTheDocument();
    expect(
      within(dialog).getByRole("textbox", { name: "Как назвать партнёру, строка 1" }),
    ).not.toHaveAttribute("aria-invalid");
    // назвал — письмо ушло
    fireEvent.change(second, { target: { value: "Кабель ВВГ 3х2,5" } });
    // ЗАКАЗ-2: все названия вписаны — красная плашка устарела и гаснет
    expect(
      within(dialog).queryByText("Укажите, как назвать строки партнёру."),
    ).not.toBeInTheDocument();
    fireEvent.click(await within(dialog).findByRole("button", { name: "Отправить письмо" }));
    expect(
      await screen.findByText(/^Заказ оформлен\. Итог письма партнёру — в карточке заказа/),
    ).toBeVisible();
  });

  it("«Подставить» вносит слова клиента в поле для правки; «Подставить все» — только в пустые", async () => {
    const sent: unknown[] = [];
    server.use(
      http.post("*/api/v1/erp/stock/orders/:number/send", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({}, { status: 500 });
      }),
    );
    const dialog = await openSend();
    const first = within(dialog).getByRole("textbox", { name: "Как назвать партнёру, строка 1" });
    const second = within(dialog).getByRole("textbox", { name: "Как назвать партнёру, строка 2" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Подставить в строку 2" }));
    expect(second).toHaveValue("Кабель из слов клиента");
    expect(first).toHaveValue("");
    // уже вписанное «Подставить все» не трогает
    fireEvent.change(second, { target: { value: "Кабель ВВГ 3х2,5" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Подставить все" }));
    expect(first).toHaveValue("Контактор для щита заказчика");
    expect(second).toHaveValue("Кабель ВВГ 3х2,5");
    // ничего не уходит, пока человек не нажал «Отправить письмо»
    expect(sent).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Отправить письмо" }));
    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]).toEqual({
      partner_names: [
        { line_id: "290", name: "Контактор для щита заказчика" },
        { line_id: "291", name: "Кабель ВВГ 3х2,5" },
      ],
    });
  });

  it("подсказка со словами клиента: есть у пустого и у изменённого поля, скрыта, когда значение равно словам", async () => {
    const dialog = await openSend();
    const first = within(dialog).getByRole("textbox", { name: "Как назвать партнёру, строка 1" });
    const hint = () => within(dialog).queryByText(/В заявке: «Контактор для щита заказчика»/);
    expect(hint()).not.toBeNull();
    expect(first.getAttribute("aria-describedby")).not.toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Подставить в строку 1" }));
    expect(first).toHaveValue("Контактор для щита заказчика");
    expect(hint()).toBeNull();
    expect(first.getAttribute("aria-describedby")).toBeNull();
    fireEvent.change(first, { target: { value: "Контактор КМ-25" } });
    expect(hint()).not.toBeNull();
    expect(first.getAttribute("aria-describedby")).not.toBeNull();
  });

  it("у одной строки «Подставить все» нет, а перенос строки во вставленном названии становится пробелом", async () => {
    patchOrderMock(ORDER, {
      status: "draft",
      sentAt: null,
      sentTo: null,
      confirmedAt: null,
      expectedDate: FUTURE,
      lines: [line(290, "Насос для стенда заказчика")],
    });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    fireEvent.click(await screen.findByRole("button", { name: "Отправить партнёру" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByRole("button", { name: "Подставить все" })).toBeNull();
    const field = within(dialog).getByRole("textbox", { name: "Как назвать партнёру, строка 1" });
    fireEvent.change(field, { target: { value: "Насос\nцентробежный" } });
    expect(field).toHaveValue("Насос центробежный");
  });
});

describe("Склад · остатки и резервы", () => {
  it("снабженец видит остаток, резерв, свободное, ожидаемый приход и ячейки", async () => {
    await openStock("supply@demo.example");
    const drive = within(
      await screen.findByRole("table", { name: "Остатки и резервы по номенклатуре" }),
    );
    const row = within(
      drive
        .getAllByText("Привод задвижки электромеханический ЭП-6М")[0]
        ?.closest("tr") as HTMLElement,
    );
    expect(row.getByText("Свободно · 6")).toBeVisible();
    expect(row.getByText("B-04-1: 4 · B-04-2: 2")).toBeVisible();
    const fasteners = within(
      drive.getAllByText("Фланец крепёжный КБ-65")[0]?.closest("tr") as HTMLElement,
    );
    expect(fasteners.getByText("Свободно · 30")).toBeVisible();
    expect(fasteners.getByText("+30")).toBeVisible();
  });

  it("«Только с резервом» оставляет товары с резервом проекта", async () => {
    await openStock("supply@demo.example");
    await screen.findByRole("table", { name: "Остатки и резервы по номенклатуре" });
    fireEvent.click(screen.getByRole("checkbox", { name: "Только с резервом" }));
    await listSettled();
    expect(await screen.findByText("Фланец крепёжный КБ-65")).toBeVisible();
    expect(screen.queryByText("Привод задвижки электромеханический ЭП-6М")).not.toBeInTheDocument();
  });

  it("карточка товара: резервы по проектам, ожидаемый приход; оприходовать растит остаток", async () => {
    await openStock("supply@demo.example");
    fireEvent.click(
      await screen.findByRole("button", { name: "Открыть товар «Фланец крепёжный КБ-65»" }),
    );
    const drawer = await screen.findByRole("dialog");
    expect(await within(drawer).findByRole("link", { name: "ПР-2026-099" })).toBeVisible();
    expect(within(drawer).getByRole("link", { name: ORDER })).toBeVisible();
    fireEvent.click(within(drawer).getByRole("button", { name: "Оприходовать или списать" }));
    const modal = (await screen.findAllByRole("dialog")).at(-1) as HTMLElement;
    fireEvent.change(within(modal).getByRole("spinbutton", { name: /Количество/ }), {
      target: { value: "5" },
    });
    fireEvent.change(within(modal).getByRole("textbox", { name: /Ячейка/ }), {
      target: { value: "C-01-1" },
    });
    fireEvent.click(within(modal).getByRole("button", { name: "Записать" }));
    expect(await screen.findByText("Остаток изменён")).toBeVisible();
    await waitFor(() => {
      expect(
        within(screen.getAllByRole("dialog")[0] as HTMLElement).getAllByText("55").length,
      ).toBeGreaterThan(0);
    });
  });

  it("менеджер читает склад, но «Оприходовать» и «Создать заказ» ему недоступны", async () => {
    await openStock("manager@demo.example");
    fireEvent.click(
      await screen.findByRole("button", { name: "Открыть товар «Фланец крепёжный КБ-65»" }),
    );
    const drawer = await screen.findByRole("dialog");
    await within(drawer).findByRole("link", { name: "ПР-2026-099" });
    expect(
      within(drawer).queryByRole("button", { name: "Оприходовать или списать" }),
    ).not.toBeInTheDocument();
    expect(
      within(drawer).queryByRole("button", { name: /Снять резерв под/ }),
    ).not.toBeInTheDocument();
  });

  it("роль без раздела «Склад» получает экран «нет доступа»", async () => {
    signIn("admin@demo.example");
    renderAt("/erp/stock");
    const denied = await screen.findByText(/нет доступа|Нет доступа|не положен/i);
    // Администратору рабочая область видна после ответа чек-листа настройки (UX-1c, S10)
    await waitFor(() => {
      expect(denied).toBeVisible();
    });
    expect(screen.queryByRole("heading", { level: 1, name: "Склад" })).not.toBeInTheDocument();
  });
});

describe("Склад · заказы партнёрам", () => {
  it("список: ЗП-номер, партнёр, ожидаемая дата и просрочка, статус, приёмка, сумма", async () => {
    await openStock("supply@demo.example", "orders");
    const table = within(await screen.findByRole("table", { name: "Заказы партнёрам" }));
    const row = within(await rowOf(ORDER));
    expect(row.getByText("ООО «Вымышленная Сталь»")).toBeVisible();
    // ЕД-3: партнёр — общая ячейка компании (логотип или буквы названия)
    expect(
      row.getByText("ООО «Вымышленная Сталь»").closest(".pf-entity__text")?.previousElementSibling,
    ).toHaveClass("pf-entity__pic--square");
    expect(row.getByText("Подтверждён")).toBeVisible();
    expect(row.getByText("Просрочен · 3 дн.")).toBeVisible();
    expect(row.getByText("0 из 30")).toBeVisible();
    expect(table.getByRole("columnheader", { name: "Сумма" })).toBeVisible();
    expect(row.getByText(/5\s?550\s?000/)).toBeVisible();
  });

  it("цены партнёров скрыты от роли без них: нет колонки «Сумма»", async () => {
    await openStock("engineer@demo.example", "orders");
    const table = within(await screen.findByRole("table", { name: "Заказы партнёрам" }));
    expect(table.queryByRole("columnheader", { name: "Сумма" })).not.toBeInTheDocument();
    expect(screen.queryByText(/5\s?550\s?000/)).not.toBeInTheDocument();
  });

  it("карточка просроченного заказа: предупреждение, состав, «Принять товар» частично и полностью", async () => {
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    expect(
      await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` }),
    ).toBeVisible();
    expect(screen.getByText(/просрочка 3 дн\./)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Принять товар" }));
    let modal = await screen.findByRole("dialog");
    fireEvent.change(await within(modal).findByRole("spinbutton", { name: /Принять/ }), {
      target: { value: "10" },
    });
    fireEvent.change(within(modal).getByRole("textbox", { name: /Ячейка для/ }), {
      target: { value: "C-02-1" },
    });
    fireEvent.change(within(modal).getByRole("textbox", { name: "Накладная партнёра" }), {
      target: { value: "НП-77" },
    });
    fireEvent.click(within(modal).getByRole("button", { name: "Принять" }));
    expect(await screen.findByText("Товар принят")).toBeVisible();
    // события заказа — одно место, вкладка «История» бокового окна (ЕД-7)
    const side = await panelEl();
    fireEvent.click(await within(side).findByRole("tab", { name: "История" }));
    expect((await within(side).findAllByText(/накладная НП-77/)).length).toBeGreaterThan(0);
    // СЦ-10: количество — в единице строки заказа, в журнале и в списке приёмок.
    expect((await screen.findAllByText(/10\sкомпл\. · накладная НП-77/)).length).toBeGreaterThan(0);
    expect(screen.getByText(/^10 компл\. \(C-02-1\)$/)).toBeVisible();
    expect(screen.getAllByText("Подтверждён").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: "Принять товар" }));
    modal = await screen.findByRole("dialog");
    expect(await within(modal).findByText("осталось 20 из 30 компл.")).toBeInTheDocument();
    fireEvent.click(within(modal).getByRole("button", { name: "Принять" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Принять товар" })).not.toBeInTheDocument();
    });
    expect(screen.getAllByText("Принят на склад").length).toBeGreaterThan(0);
  });

  it("ORDER-DATE-1: кнопка в плашке просрочки меняет ожидаемую дату — дата из календаря и причина", async () => {
    const sent: unknown[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.url.endsWith("/expected-date"))
        void request
          .clone()
          .json()
          .then((b) => sent.push(b));
    });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    const banner = (await screen.findByText(/просрочка 3 дн\./)).closest<HTMLElement>(".ant-alert");
    if (!banner) throw new Error("no overdue banner");
    fireEvent.click(within(banner).getByRole("button", { name: "Изменить ожидаемую дату" }));
    // кнопка одна: в шапке её нет, пока стоит плашка
    const modal = await screen.findByRole("dialog");
    const submit = within(modal).getByRole("button", { name: "Изменить дату" });
    expect(submit).toBeDisabled();
    const next = dayjs(companyToday()).add(14, "day").format("YYYY-MM-DD");
    fillDate(within(modal).getByLabelText("Новая дата"), next);
    expect(submit).toBeDisabled();
    fireEvent.change(within(modal).getByRole("textbox", { name: "Причина" }), {
      target: { value: "  Партнёр сообщил по телефону  " },
    });
    fireEvent.click(submit);
    expect(await screen.findByText("Ожидаемая дата изменена")).toBeVisible();
    expect(sent).toEqual([{ expected_date: next, reason: "Партнёр сообщил по телефону" }]);
    await waitFor(() => {
      expect(screen.queryByText(/просрочка 3 дн\./)).not.toBeInTheDocument();
    });
    const side = await panelEl();
    fireEvent.click(await within(side).findByRole("tab", { name: "История" }));
    expect(await within(side).findByText(/Партнёр сообщил по телефону/)).toBeInTheDocument();
  });

  it("ORDER-DATE-1: без действия от сервера нет кнопки, и плашка не просит менять дату", async () => {
    signIn("manager@demo.example");
    renderAt(ORDER_PATH);
    const banner = await screen.findByText(/просрочка 3 дн\./);
    expect(banner).not.toHaveTextContent("обновите");
    expect(
      screen.queryByRole("button", { name: "Изменить ожидаемую дату" }),
    ).not.toBeInTheDocument();
  });

  it("ORDER-DATE-1: черновик без поставщика — подсказка называет кнопку, за которой и поставщик, и дата", async () => {
    const number = seedDraftOrder();
    patchOrderMock(number, { supplierId: 0 });
    signIn("supply@demo.example");
    renderAt(`/erp/stock/${encodeURIComponent(number)}`);
    expect(await screen.findByText(/кнопка «Выбрать поставщика»/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Выбрать поставщика" }));
    const modal = await screen.findByRole("dialog");
    expect(within(modal).getByLabelText("Ожидаемая дата")).toBeInTheDocument();
  });

  it("новый заказ: черновик → отправлен (письмо в журнале) → подтверждён; недопустимые кнопки не показываются", async () => {
    await openStock("supply@demo.example", "orders");
    // новый заказ — страница с секциями (platform-frontend.md §4.1a)
    fireEvent.click(await screen.findByRole("link", { name: "Создать заказ" }));
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    const modal = document.body;
    await pickCompany(
      within(modal).getByRole("combobox", { name: "Партнёр" }),
      "Сталь",
      "ООО «Вымышленная Сталь»",
    );
    fireEvent.click(screen.getByRole("button", { name: /^Строки/, expanded: false }));
    fireEvent.mouseDown(within(modal).getByRole("combobox", { name: "Товар, строка 1" }));
    fireEvent.change(within(modal).getByRole("combobox", { name: "Товар, строка 1" }), {
      target: { value: "насос" },
    });
    fireEvent.click(
      await screen.findByText(/Насос центробежный Н65 марки 1\/11/, {
        selector: ".ant-select-item-option-content",
      }),
    );
    fireEvent.change(within(modal).getByRole("spinbutton", { name: "Количество, строка 1" }), {
      target: { value: "4" },
    });
    // СЦ-10: без цены и ожидаемой даты заказ партнёру не уходит.
    fireEvent.change(
      within(modal).getByRole("textbox", { name: "Цена партнёра за единицу, строка 1" }),
      {
        target: { value: "250" },
      },
    );
    fillDate(within(modal).getByLabelText("Ожидаемая дата"), FUTURE);
    fireEvent.click(within(modal).getByRole("button", { name: "Создать черновик" }));

    const year = String(new Date().getFullYear());
    expect(
      await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ЗП-${year}-030` }),
    ).toBeVisible();
    expect(screen.getAllByText("Черновик").length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "Принять товар" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Партнёр подтвердил" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Отправить партнёру" }));
    const send = await screen.findByRole("dialog");
    fireEvent.click(within(send).getByRole("button", { name: "Отправить письмо" }));
    // 0.10 (FR-12): «отправлено» не пишем заранее — письмо в очереди почтового сервиса, итог в карточке
    expect(
      await screen.findByText(/^Заказ оформлен\. Итог письма партнёру — в карточке заказа/),
    ).toBeVisible();
    await screen.findByRole("button", { name: "Партнёр подтвердил" });
    expect(screen.getAllByText(/sales@steel\.example/).length).toBeGreaterThan(0);
    expect(screen.getByText("в очереди почты — итог появится здесь")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Партнёр подтвердил" }));
    const confirm = await screen.findByRole("dialog");
    const submit = within(confirm).getByRole("button", { name: "Подтвердить" });
    // Ожидаемая дата заказа (без неё он не ушёл бы, СЦ-10) подставлена — партнёр подтвердил её или новую;
    // не хватает только «как партнёр подтвердил» (ПАРТНЁР-ЗА-2).
    expect(submit).toBeDisabled();
    await chooseOption(within(confirm).getByLabelText(/Как партнёр/), "телефон");
    fireEvent.change(within(confirm).getByRole("textbox", { name: "Кто у партнёра" }), {
      target: { value: "Иванов И." },
    });
    await waitFor(() => {
      expect(submit).toBeEnabled();
    });
    // Б-2: без даты «Подтвердить» неактивна и говорит почему
    fillDate(within(confirm).getByLabelText("Подтверждённая дата поставки"), "");
    await waitFor(() => {
      expect(submit).toBeDisabled();
    });
    expect(submit).toHaveAccessibleDescription("Укажите подтверждённую дату поставки.");
    fillDate(within(confirm).getByLabelText("Подтверждённая дата поставки"), "2099-01-15");
    fireEvent.click(submit);
    expect(await screen.findByText("Заказ подтверждён")).toBeVisible();
    await screen.findByRole("button", { name: "Принять товар" });
    expect(screen.queryByRole("button", { name: "Отправить партнёру" })).not.toBeInTheDocument();
  });

  it("WAY-OUT-3: ссылку партнёра отозвали — блок предлагает отправить заказ повторно, после отправки не предлагает", async () => {
    patchOrderMock(ORDER, {
      status: "sent",
      sentAt: "2026-11-20T09:00:00+05:00",
      sentTo: "sales@steel.example",
      mail: { state: "sent", reason: null },
    });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    const title = await screen.findByRole("heading", { name: "Ссылка партнёра в Кабинете" });
    const card = title.closest<HTMLElement>(".ant-card");
    if (!card) throw new Error("нет блока ссылки партнёра");

    fireEvent.click(within(card).getByRole("button", { name: "Отозвать ссылку" }));
    await confirmDialog();
    fireEvent.click(await within(card).findByRole("button", { name: "Отправить повторно" }));
    fireEvent.click(await screen.findByRole("button", { name: "Отправить письмо" }));

    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Отправить повторно" })).not.toBeInTheDocument();
    });
  });

  it("письмо партнёру не ушло: главная кнопка «Отправить повторно», письмо уходит снова, статус не меняется (Б-5)", async () => {
    patchOrderMock(ORDER, {
      status: "sent",
      sentAt: "2026-11-20T09:00:00+05:00",
      sentTo: "sales@steel.example",
      mail: { state: "failed", reason: "smtp_not_configured" },
    });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    expect(
      await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` }),
    ).toBeVisible();
    // «Партнёр подтвердил» остаётся рядом, но главное — повтор письма
    expect(screen.getByRole("button", { name: "Партнёр подтвердил" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Отправить повторно" }));
    const send = await screen.findByRole("dialog");
    // WAY-OUT-3: the window offers the address the order went to
    expect(within(send).getByDisplayValue("sales@steel.example")).toBeInTheDocument();
    fireEvent.click(within(send).getByRole("button", { name: "Отправить письмо" }));
    expect(
      await screen.findByText(/^Заказ оформлен\. Итог письма партнёру — в карточке заказа/),
    ).toBeVisible();
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Отправить повторно" })).not.toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Партнёр подтвердил" })).toBeVisible();
  });

  it("СНАБ-1: пока письмо не ушло, статус не «Отправлен поставщику»: не ушло — «Не отправлен» с причиной и следующим действием", async () => {
    patchOrderMock(ORDER, {
      status: "sent",
      sentAt: "2026-11-20T09:00:00+05:00",
      sentTo: "sales@steel.example",
      mail: { state: "failed", reason: "smtp_not_configured" },
    });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` });
    expect(screen.getByText("Не отправлен")).toBeVisible();
    expect(screen.queryByText("Отправлен поставщику")).not.toBeInTheDocument();
    expect(screen.getByText("Письмо партнёру не ушло: почта не настроена.")).toBeVisible();
    // сотруднику без доступа к настройкам почты ссылку не показываем: она вела бы в «Нет доступа»
    expect(screen.queryByRole("link", { name: "Открыть настройки почты" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Отправьте повторно/)).not.toBeInTheDocument();
    // причина и ссылка — только в плашке; строка «Письмо партнёру» не повторяет их
    expect(screen.queryByText(/Подключения/)).not.toBeInTheDocument();
    // адрес партнёра не стоит рядом с «Оформлен»: он только в строке «Почта партнёра»
    expect(
      screen.queryByText(/Оформлен.*sales@steel\.example|·\s*sales@steel\.example/),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Отправить повторно" })).toBeVisible();
    // строка с временем и адресом и запись журнала не говорят «отправлен», пока письмо не ушло
    expect(screen.getByText("Оформлен")).toBeVisible();
    expect(screen.queryByText("Отправлен", { exact: true })).not.toBeInTheDocument();
    expect(screen.queryByText("Отправлен партнёру")).not.toBeInTheDocument();
  });

  it("СНАБ-1: тому, кто может открыть настройки почты, плашка даёт ссылку на них", async () => {
    patchOrderMock(ORDER, {
      status: "sent",
      sentAt: "2026-11-20T09:00:00+05:00",
      sentTo: "sales@steel.example",
      mail: { state: "failed", reason: "smtp_not_configured" },
    });
    signIn("all@demo.example");
    renderAt(ORDER_PATH);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` });
    expect(screen.getByRole("link", { name: "Открыть настройки почты" })).toHaveAttribute(
      "href",
      "/admin/mail",
    );
  });

  it("СНАБ-1: сбой отправки — «Отправьте повторно» без ссылки на настройки почты", async () => {
    patchOrderMock(ORDER, {
      status: "sent",
      sentAt: "2026-11-20T09:00:00+05:00",
      sentTo: "sales@steel.example",
      mail: { state: "failed", reason: "unavailable" },
    });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` });
    expect(screen.getByText("Письмо партнёру не ушло. Отправьте повторно.")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Открыть настройки почты" })).not.toBeInTheDocument();
  });

  it("СНАБ-1: письмо в очереди почты — «Письмо уходит», ушло — «Отправлен поставщику»", async () => {
    patchOrderMock(ORDER, {
      status: "sent",
      sentAt: "2026-11-20T09:00:00+05:00",
      mail: { state: "queued", reason: null },
    });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` });
    expect(screen.getByText("Письмо уходит")).toBeVisible();
    expect(screen.queryByText("Отправлен поставщику")).not.toBeInTheDocument();
    expect(screen.queryByText(/Письмо партнёру не ушло/)).not.toBeInTheDocument();
    expect(screen.getByText("Оформлен")).toBeVisible();
    expect(screen.queryByText("Отправлен", { exact: true })).not.toBeInTheDocument();
  });

  it("ЗАКАЗ-2: письмо не ушло — подтверждение требует «Передан вручную», в карточке «Передан вручную» вместо сбоя", async () => {
    patchOrderMock(ORDER, {
      status: "sent",
      sentAt: "2026-11-20T09:00:00+05:00",
      sentTo: "sales@steel.example",
      mail: { state: "failed", reason: "unavailable" },
    });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` });
    fireEvent.click(screen.getByRole("button", { name: "Партнёр подтвердил" }));
    const confirm = await screen.findByRole("dialog");
    const submit = within(confirm).getByRole("button", { name: "Подтвердить" });
    expect(within(confirm).getByText("Как партнёр получил и подтвердил заказ")).toBeInTheDocument();
    // «по почте» не предлагается; без выбора «Подтвердить» неактивна и говорит почему
    expect(within(confirm).queryByText(/по почте/i)).not.toBeInTheDocument();
    expect(submit).toBeDisabled();
    expect(submit).toHaveAccessibleDescription("Укажите, как, кто у партнёра и когда.");
    // ПАРТНЁР-ЗА-2: канал и человек у партнёра — он же «передан вручную»
    await chooseOption(
      within(confirm).getByLabelText("Как партнёр получил и подтвердил заказ"),
      "телефон",
    );
    fireEvent.change(within(confirm).getByRole("textbox", { name: "Кто у партнёра" }), {
      target: { value: "Иванов И." },
    });
    await waitFor(() => {
      expect(submit).toBeEnabled();
    });
    fireEvent.change(within(confirm).getByRole("textbox", { name: "Заметка" }), {
      target: { value: "по телефону" },
    });
    fireEvent.click(submit);
    expect(await screen.findByText("Заказ подтверждён")).toBeVisible();
    expect(screen.getByText("Передан вручную · по телефону")).toBeVisible();
    expect(screen.queryByText(/не отправлено/)).not.toBeInTheDocument();
  });

  it("ПАРТНЁР-ЗА-2: партнёр с Кабинетом — «Партнёр подтвердил» и «Партнёр отгрузил» записывает сотрудник, карточка показывает источник и автора", async () => {
    patchOrderMock(ORDER, {
      status: "sent",
      sentAt: "2026-11-20T09:00:00+05:00",
      cabinetPartner: true,
    });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` });
    expect(screen.queryByRole("button", { name: "Партнёр отгрузил" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Партнёр подтвердил" }));
    const confirm = await screen.findByRole("dialog");
    expect(within(confirm).queryByText("Как партнёр получил и подтвердил заказ")).toBeNull();
    const submit = within(confirm).getByRole("button", { name: "Подтвердить" });
    expect(submit).toBeDisabled();
    await chooseOption(within(confirm).getByLabelText("Как партнёр подтвердил"), "почта");
    fireEvent.change(within(confirm).getByRole("textbox", { name: "Кто у партнёра" }), {
      target: { value: "Иванов И." },
    });
    fireEvent.change(within(confirm).getByRole("textbox", { name: /Комментарий/ }), {
      target: { value: "обещал к пятнице" },
    });
    await waitFor(() => {
      expect(submit).toBeEnabled();
    });
    fireEvent.click(submit);
    expect(await screen.findByText("Заказ подтверждён")).toBeVisible();
    expect(screen.getByText(/Почта · сообщил Иванов И\. · записал/)).toBeVisible();
    expect(screen.getByText(/Комментарий: обещал к пятнице/)).toBeVisible();

    fireEvent.click(await screen.findByRole("button", { name: "Партнёр отгрузил" }));
    const ship = await screen.findByRole("dialog");
    const record = within(ship).getByRole("button", { name: "Записать" });
    expect(record).toBeDisabled();
    fireEvent.change(within(ship).getByRole("textbox", { name: "Накладная" }), {
      target: { value: "ТН-77" },
    });
    fillDate(within(ship).getByLabelText("Дата отгрузки"), "2099-01-05");
    await chooseOption(within(ship).getByLabelText("Как партнёр сообщил"), "мессенджер");
    fireEvent.change(within(ship).getByRole("textbox", { name: "Кто у партнёра" }), {
      target: { value: "Сидоров С." },
    });
    fireEvent.change(within(ship).getByRole("textbox", { name: /Комментарий/ }), {
      target: { value: "ждёт машину" },
    });
    await waitFor(() => {
      expect(record).toBeEnabled();
    });
    fireEvent.click(record);
    expect(await screen.findByText("Отгрузка записана")).toBeVisible();
    // дата отгрузки и дата сообщения — разные, в карточке видны обе
    expect(
      await screen.findByText(
        /ТН-77 · 05\.01\.2099 · Мессенджер · сообщил Сидоров С\., \d{2}\.\d{2}\.\d{4} · записал/,
      ),
    ).toBeVisible();
    expect(screen.getByText(/Комментарий: ждёт машину/)).toBeVisible();
  });

  it("ЗАКАЗ-2: письмо ушло — подтверждение без «передан вручную», только «как подтвердил»", async () => {
    patchOrderMock(ORDER, { status: "sent", sentAt: "2026-11-20T09:00:00+05:00" });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` });
    fireEvent.click(screen.getByRole("button", { name: "Партнёр подтвердил" }));
    const confirm = await screen.findByRole("dialog");
    expect(within(confirm).queryByText("Как партнёр получил и подтвердил заказ")).toBeNull();
    expect(within(confirm).queryByRole("textbox", { name: "Заметка" })).toBeNull();
    expect(within(confirm).getByText("Как партнёр подтвердил")).toBeInTheDocument();
  });

  it("ЗАКАЗ-2: отмена требует причину, причина видна в плашке и журнале", async () => {
    patchOrderMock(ORDER, { status: "sent", sentAt: "2026-11-20T09:00:00+05:00" });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` });
    fireEvent.click(screen.getByRole("button", { name: "Отменить заказ" }));
    const dialog = await screen.findByRole("dialog");
    const submit = within(dialog).getByRole("button", { name: "Отменить заказ" });
    expect(submit).toBeDisabled();
    expect(submit).toHaveAccessibleDescription("Укажите причину отмены.");
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Причина" }), {
      target: { value: "Цена выросла" },
    });
    fireEvent.click(submit);
    expect(await screen.findByText("Заказ отменён. Причина: Цена выросла")).toBeVisible();
    expect(screen.queryByText(/Причина: —/)).not.toBeInTheDocument();
  });

  it("письмо ушло: «Отправить повторно» не предлагается", async () => {
    patchOrderMock(ORDER, { status: "sent", sentAt: "2026-11-20T09:00:00+05:00" });
    signIn("supply@demo.example");
    renderAt(ORDER_PATH);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` });
    expect(screen.getByRole("button", { name: "Партнёр подтвердил" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Отправить повторно" })).not.toBeInTheDocument();
  });

  it("внутреннее примечание и комментарий партнёру: разные поля; комментарий правится в черновике (СЦ-10)", async () => {
    await openStock("supply@demo.example", "orders");
    fireEvent.click(await screen.findByRole("link", { name: "Создать заказ" }));
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    const page = document.body;
    await pickCompany(
      within(page).getByRole("combobox", { name: "Партнёр" }),
      "Сталь",
      "ООО «Вымышленная Сталь»",
    );
    fireEvent.click(screen.getByRole("button", { name: /^Строки/, expanded: false }));
    expect(screen.getByText("Партнёр его не увидит.")).toBeVisible();
    fireEvent.change(within(page).getByLabelText("Внутреннее примечание"), {
      target: { value: "Под проект клиента" },
    });
    fireEvent.change(within(page).getByLabelText("Комментарий партнёру"), {
      target: { value: "Отгрузка до станции Сергели" },
    });
    fireEvent.mouseDown(within(page).getByRole("combobox", { name: "Товар, строка 1" }));
    fireEvent.change(within(page).getByRole("combobox", { name: "Товар, строка 1" }), {
      target: { value: "насос" },
    });
    fireEvent.click(
      await screen.findByText(/Насос центробежный Н65 марки 1\/11/, {
        selector: ".ant-select-item-option-content",
      }),
    );
    fireEvent.change(within(page).getByRole("spinbutton", { name: "Количество, строка 1" }), {
      target: { value: "1" },
    });
    // СЦ-10: без цены и ожидаемой даты заказ партнёру не уходит.
    fireEvent.change(
      within(page).getByRole("textbox", { name: "Цена партнёра за единицу, строка 1" }),
      {
        target: { value: "250" },
      },
    );
    fillDate(within(page).getByLabelText("Ожидаемая дата"), FUTURE);
    fireEvent.click(within(page).getByRole("button", { name: "Создать черновик" }));

    await screen.findByRole("button", { name: "Отправить партнёру" });
    expect(screen.getByText("Отгрузка до станции Сергели")).toBeVisible();
    expect(screen.getByText("Под проект клиента")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Изменить" }));
    const edit = await screen.findByRole("dialog");
    fireEvent.change(within(edit).getByLabelText("Комментарий партнёру"), {
      target: { value: "Отгрузка двумя партиями" },
    });
    fireEvent.click(within(edit).getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("Заказ сохранён")).toBeVisible();
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(
      screen.getByText("Отгрузка двумя партиями", { selector: ":not(textarea)" }),
    ).toBeVisible();
    expect(screen.queryByText("Отгрузка до станции Сергели")).not.toBeInTheDocument();
  });

  it("партнёр без почты: отправка требует адрес", async () => {
    await openStock("supply@demo.example", "orders");
    // новый заказ — страница с секциями (platform-frontend.md §4.1a)
    fireEvent.click(await screen.findByRole("link", { name: "Создать заказ" }));
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    const modal = document.body;
    await pickCompany(
      within(modal).getByRole("combobox", { name: "Партнёр" }),
      "Лес",
      "ООО «Пример Лес»",
    );
    fireEvent.click(screen.getByRole("button", { name: /^Строки/, expanded: false }));
    fireEvent.mouseDown(within(modal).getByRole("combobox", { name: "Товар, строка 1" }));
    fireEvent.change(within(modal).getByRole("combobox", { name: "Товар, строка 1" }), {
      target: { value: "труб" },
    });
    fireEvent.click(
      await screen.findByText(/Труба стальная/, { selector: ".ant-select-item-option-content" }),
    );
    fireEvent.change(within(modal).getByRole("spinbutton", { name: "Количество, строка 1" }), {
      target: { value: "2" },
    });
    // СЦ-10: без цены и ожидаемой даты заказ партнёру не уходит.
    fireEvent.change(
      within(modal).getByRole("textbox", { name: "Цена партнёра за единицу, строка 1" }),
      {
        target: { value: "250" },
      },
    );
    fillDate(within(modal).getByLabelText("Ожидаемая дата"), FUTURE);
    fireEvent.click(within(modal).getByRole("button", { name: "Создать черновик" }));
    await screen.findByRole("button", { name: "Отправить партнёру" });
    fireEvent.click(screen.getByRole("button", { name: "Отправить партнёру" }));
    const send = await screen.findByRole("dialog");
    const sendSubmit = within(send).getByRole("button", { name: "Отправить письмо" });
    expect(sendSubmit).toBeDisabled();
    expect(sendSubmit).toHaveAccessibleDescription(
      "Укажите адрес партнёра — без него письмо не уйдёт.",
    );
    fireEvent.change(within(send).getByLabelText("Адрес для письма"), {
      target: { value: "orders@lumber.example" },
    });
    fireEvent.click(within(send).getByRole("button", { name: "Отправить письмо" }));
    expect(
      await screen.findByText(/^Заказ оформлен\. Итог письма партнёру — в карточке заказа/),
    ).toBeVisible();
  });
});

describe("Склад · приёмка и отгрузки", () => {
  it("«Приёмка»: строка заказа ждёт товара; «Принять» открывает приёмку этой строки", async () => {
    await openStock("supply@demo.example", "receipts");
    const row = within(await rowOf(ORDER));
    expect(row.getByText("Просрочен")).toBeVisible();
    fireEvent.click(
      row.getByRole("button", { name: `Принять «Фланец крепёжный КБ-65» по заказу ${ORDER}` }),
    );
    const modal = await screen.findByRole("dialog");
    expect(await within(modal).findByText("осталось 30 из 30 компл.")).toBeInTheDocument();
  });

  it("ЕД-4: журнал принятого — строки позицией (миниатюра, название, наш артикул), а не текстом через «;»", async () => {
    const line = (name: string, sku: string, id: string, quantity: number) => ({
      name,
      item: {
        id,
        name,
        sku,
        kind: "goods" as const,
        thumbnail: `/api/v1/erp/catalog/items/${id}/thumbnail?v=1`,
      },
      quantity,
      cell: "A-01-1",
      units: [],
      expiry_date: null,
      doc_number: null,
      doc_valid_until: null,
    });
    server.use(
      http.get("*/api/v1/erp/stock/receipts", () =>
        HttpResponse.json({
          pending: [],
          done: [
            {
              id: "7",
              order_number: ORDER,
              order_path: ORDER_PATH,
              supplier: "Вымышленная Сталь",
              received_at: "2026-11-20T08:00:00Z",
              received_by: { id: "u-demo-supply", name: "Демо Снабженцев", initials: "ДС" },
              supplier_doc: "НКЛ-12",
              quantity: 5,
              lines: [
                line("Насос Н65", "RT-00031", "31", 3),
                line("Скрепление КБ-65", "RT-00042", "42", 2),
              ],
            },
          ],
          rights: { manage: true, ship: false },
        }),
      ),
    );
    await openStock("supply@demo.example", "receipts");
    const journal = await screen.findByRole("table", { name: "Последние приёмки" });
    expect(journal.querySelectorAll("tbody td:nth-child(2) .pf-entity")).toHaveLength(2);
    expect(within(journal).getByText("RT-00031")).toBeVisible();
    expect(within(journal).getByText("RT-00042")).toBeVisible();
    expect(journal.querySelectorAll('img[src*="/thumbnail?v="]')).toHaveLength(2);
    // заказ, партнёр и накладная — один раз на приёмку
    expect(within(journal).getAllByRole("link", { name: ORDER })).toHaveLength(1);
    expect(within(journal).getByText("накладная НКЛ-12")).toBeVisible();
    expect(journal.textContent).not.toContain("; ");
  });

  it("WAY-OUT #11: без права на склад отгрузка называет, кто её оформляет", async () => {
    await openStock("accountant@demo.example", "shipments");
    fireEvent.change(screen.getByRole("searchbox", { name: "Номер проекта" }), {
      target: { value: "ПР-2026-099" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Найти резервы" }));
    expect(await screen.findByText(/Отгрузку оформляет сотрудник с правом на склад/)).toBeVisible();
    expect((await screen.findByTestId("who-can")).textContent).toMatch(/^Это могут: .+\.$/);
  });

  it("отгрузка по проекту: резервы проекта → накладная ОТГ, резерв и остаток уменьшаются", async () => {
    await openStock("supply@demo.example", "shipments");
    fireEvent.change(screen.getByRole("searchbox", { name: "Номер проекта" }), {
      target: { value: "ПР-2026-099" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Найти резервы" }));
    const input = await screen.findByRole("spinbutton", {
      name: "Отгрузить, «Фланец крепёжный КБ-65»",
    });
    expect(input).toHaveValue("20");
    // Б-2: без количества кнопка неактивна, причина названа
    fireEvent.change(input, { target: { value: "0" } });
    expect(screen.getByRole("button", { name: "Отгрузить" })).toHaveAccessibleDescription(
      "Укажите количество хотя бы по одной позиции.",
    );
    fireEvent.change(input, { target: { value: "8" } });
    fireEvent.change(screen.getByLabelText("Трек-номер"), { target: { value: "TRK-100" } });
    fireEvent.click(screen.getByRole("button", { name: "Отгрузить" }));
    expect(await screen.findByText(/Отгружено, накладная ОТГ-\d{4}-001/)).toBeVisible();
    const table = within(await screen.findByRole("table", { name: "Отгрузки по проектам" }));
    expect(table.getByText("TRK-100")).toBeVisible();
    expect(await screen.findByText("в резерве 12 из 20")).toBeVisible();
  });

  it("СЦ-9: отгрузка открыта из «Моих задач» с ?request= — проект уже найден, резервы показаны", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/stock?view=shipments&request=ПР-2026-099");
    expect(await screen.findByRole("searchbox", { name: "Номер проекта" })).toHaveValue(
      "ПР-2026-099",
    );
    expect(
      await screen.findByRole("spinbutton", { name: "Отгрузить, «Фланец крепёжный КБ-65»" }),
    ).toHaveValue("20");
  });

  it("СЦ-9: новый заказ открыт с ?mode=shortage&request= — режим и номер проекта подставлены", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/stock/new?mode=shortage&request=ПР-2026-099");
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    expect(await screen.findByRole("radio", { name: "На дефицит заявки" })).toBeChecked();
    expect(screen.getByRole("textbox", { name: /Номер заявки|Заявка|Проект/ })).toHaveValue(
      "ПР-2026-099",
    );
  });

  it("ЕД-6: партнёр заказа выбирается из контрагентов, а не вписывается; роль формы — «поставщик»; в ERP уходит id выбранной компании", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/stock/new?mode=shortage&request=ПР-2026-099");
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    let asked: URLSearchParams | undefined;
    const sent: unknown[] = [];
    server.use(
      http.get("*/people/counterparties", ({ request }) => {
        asked = new URL(request.url).searchParams;
        return undefined;
      }),
      http.post("*/erp/stock/orders/from-request", async ({ request }) => {
        sent.push(await request.clone().json());
        return undefined;
      }),
    );
    const partner = await screen.findByRole("combobox", { name: "Партнёр" });
    // вписанный текст партнёром не становится: создать нельзя, поле просит выбор
    searchCompany(partner, "Левый ООО");
    fireEvent.click(screen.getByRole("button", { name: "Создать черновик" }));
    expect(await screen.findByText("Выберите партнёра")).toBeInTheDocument();
    expect(sent).toEqual([]);
    await waitFor(() => {
      expect(asked?.get("role")).toBe("supplier");
    });
    await pickCompany(partner, "Сталь", "ООО «Вымышленная Сталь»");
    fireEvent.click(screen.getByRole("button", { name: "Создать черновик" }));
    await waitFor(() => {
      expect(sent).toEqual([{ request: "ПР-2026-099", supplier_id: "5" }]);
    });
  });

  it("ЕД-6: роль поставщика ставится при «Создать черновик», а не при выборе; отказ — без заказа", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/stock/new?mode=shortage&request=ПР-2026-099");
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    const marked: unknown[] = [];
    const sent: unknown[] = [];
    let status = 403;
    server.use(
      http.post("*/people/counterparties/:id/roles", async ({ request }) => {
        marked.push(await request.clone().json());
        return status === 0
          ? undefined
          : HttpResponse.json({ code: "FORBIDDEN", message: "Нет.", source: "erp" }, { status });
      }),
      http.post("*/erp/stock/orders/from-request", async ({ request }) => {
        sent.push(await request.clone().json());
        return undefined;
      }),
    );
    const partner = await screen.findByRole("combobox", { name: "Партнёр" });
    await pickCompany(partner, "Демо-Путь", "АО «Демо-Путь»");
    expect(marked).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Создать черновик" }));
    expect(
      await screen.findByText(/Не удалось отметить компанию поставщиком: нет права/),
    ).toBeVisible();
    expect(sent).toEqual([]);
    status = 0;
    fireEvent.click(screen.getByRole("button", { name: "Создать черновик" }));
    await waitFor(() => {
      expect(sent).toEqual([{ request: "ПР-2026-099", supplier_id: "7" }]);
    });
    expect(marked).toHaveLength(2);
  });

  it("СНАБ-1: партнёр, которого заказ не принял, — отказ словами остаётся на экране и уходит при смене партнёра", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/stock/new?mode=shortage&request=ПР-2026-099");
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    // путь страницы называет её словами, а не «new»
    const crumbs = screen.getByRole("navigation", { name: "Хлебные крошки" });
    expect(within(crumbs).getByText("Новый заказ")).toBeVisible();
    expect(within(crumbs).queryByText("new")).not.toBeInTheDocument();
    const partner = await screen.findByRole("combobox", { name: "Партнёр" });
    const long =
      "Northern Industrial Components and Mechanical Equipment — Regional Supply Partner (Central Asia) LLC";
    await pickCompany(partner, "Northern", long);
    fireEvent.click(screen.getByRole("button", { name: "Создать черновик" }));
    const refusal = await screen.findByRole("alert");
    expect(refusal).toHaveTextContent("Компания в архиве.");
    expect(refusal).not.toHaveTextContent(" или ");
    // не исчезает сам и не прячется в сообщение, которое пропадёт
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(screen.getByRole("alert")).toBe(refusal);
    await pickCompany(partner, "Сталь", "ООО «Вымышленная Сталь»");
    await waitFor(() => {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });

  it("PO-DRAFT-1: «Дефицита нет» называет заказы этой заявки ссылками; смена партнёра убирает отказ", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/stock/new?mode=shortage&request=ПР-2026-099");
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    server.use(
      http.post("*/erp/stock/orders/from-request", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "Дефицита нет: всё удержано резервом или уже заказано.",
            source: "erp",
            details: {
              reason: "no_shortage",
              orders: ["007", "008", "009"].map((n) => ({
                number: `PO-2026-${n}`,
                status: "draft",
              })),
            },
          },
          { status: 409 },
        ),
      ),
    );
    const partner = await screen.findByRole("combobox", { name: "Партнёр" });
    await pickCompany(partner, "Сталь", "ООО «Вымышленная Сталь»");
    fireEvent.click(screen.getByRole("button", { name: "Создать черновик" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Дефицита нет");
    const link = screen.getByRole("link", { name: "Открыть PO-2026-007" });
    expect(link).toHaveAttribute("href", "/erp/stock/PO-2026-007");
    for (const other of ["PO-2026-008", "PO-2026-009"]) {
      expect(screen.getByRole("link", { name: `Открыть ${other}` })).toBeVisible();
    }
    await pickCompany(partner, "Демо-Путь", "АО «Демо-Путь»");
    await waitFor(() => {
      expect(screen.queryByRole("link", { name: "Открыть PO-2026-007" })).not.toBeInTheDocument();
    });
  });

  it("Х-18: шаг «Строки» без количества не получает галочку; с количеством — получает", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/stock/new");
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    const page = document.body;
    fireEvent.click(screen.getByRole("button", { name: /^Строки/, expanded: false }));
    fireEvent.mouseDown(within(page).getByRole("combobox", { name: "Товар, строка 1" }));
    fireEvent.change(within(page).getByRole("combobox", { name: "Товар, строка 1" }), {
      target: { value: "насос" },
    });
    fireEvent.click(
      await screen.findByText(/Насос центробежный Н65 марки 1\/11/, {
        selector: ".ant-select-item-option-content",
      }),
    );
    const lines = () => screen.getByRole("button", { name: /^Строки/ });
    fireEvent.click(screen.getByRole("button", { name: /^Партнёр и способ/, expanded: false }));
    expect(tickOf(lines())).toBe(false); // позиция выбрана, количества нет — форма это не пропустит
    fireEvent.click(lines());
    fireEvent.change(within(page).getByRole("spinbutton", { name: "Количество, строка 1" }), {
      target: { value: "3" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Партнёр и способ/, expanded: false }));
    expect(tickOf(lines())).toBe(true);
  });

  it("Х-18: шаг «Партнёр и способ» получает галочку только по проверке; пока её нет — на шаге названо, чего не хватает", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/stock/new");
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    const first = () => screen.getByRole("button", { name: /^Партнёр и способ/ });
    // пока шаг не покидали, он не пестрит требованиями
    expect(
      within(screen.getByRole("region", { name: /^Партнёр и способ/ })).queryByText(
        "Чтобы шаг был готов:",
      ),
    ).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Строки/, expanded: false }));
    expect(tickOf(first())).toBe(false);
    fireEvent.click(first());
    const section = screen.getByRole("region", { name: /^Партнёр и способ/ });
    expect(within(section).getByText("Чтобы шаг был готов:")).toBeVisible();
    expect(within(section).getByText("Выберите партнёра")).toBeVisible();

    const partner = await screen.findByRole("combobox", { name: "Партнёр" });
    await pickCompany(partner, "Демо-Путь", "АО «Демо-Путь»");
    fireEvent.click(screen.getByRole("button", { name: /^Строки/, expanded: false }));
    expect(tickOf(first())).toBe(true);
  });

  it("непроект (заявка ЗВ) не отгружается: понятный отказ", async () => {
    await openStock("supply@demo.example", "shipments");
    fireEvent.change(screen.getByRole("searchbox", { name: "Номер проекта" }), {
      target: { value: "ЗВ-2026-097" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Найти резервы" }));
    expect(await screen.findByText("Резервов нет")).toBeVisible();
  });
});

async function createUnpricedDraft(options: { price?: string } = {}) {
  await openStock("supply@demo.example", "orders");
  fireEvent.click(await screen.findByRole("link", { name: "Создать заказ" }));
  await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
  const page = document.body;
  await pickCompany(
    within(page).getByRole("combobox", { name: "Партнёр" }),
    "Сталь",
    "ООО «Вымышленная Сталь»",
  );
  fireEvent.click(screen.getByRole("button", { name: /^Строки/, expanded: false }));
  fireEvent.mouseDown(within(page).getByRole("combobox", { name: "Товар, строка 1" }));
  fireEvent.change(within(page).getByRole("combobox", { name: "Товар, строка 1" }), {
    target: { value: "насос" },
  });
  fireEvent.click(
    await screen.findByText(/Насос центробежный Н65 марки 1\/11/, {
      selector: ".ant-select-item-option-content",
    }),
  );
  fireEvent.change(within(page).getByRole("spinbutton", { name: "Количество, строка 1" }), {
    target: { value: "1" },
  });
  if (options.price) {
    fireEvent.change(
      within(page).getByRole("textbox", { name: "Цена партнёра за единицу, строка 1" }),
      {
        target: { value: options.price },
      },
    );
  }
  fireEvent.click(within(page).getByRole("button", { name: "Создать черновик" }));
}

describe("Склад · заказ без цены и даты не уходит партнёру (СЦ-10)", () => {
  it("карточка говорит, чего не хватает; цена и дата в «Изменить» открывают отправку", async () => {
    await openStock("supply@demo.example", "orders");
    fireEvent.click(await screen.findByRole("link", { name: "Создать заказ" }));
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    const page = document.body;
    await pickCompany(
      within(page).getByRole("combobox", { name: "Партнёр" }),
      "Сталь",
      "ООО «Вымышленная Сталь»",
    );
    fireEvent.click(screen.getByRole("button", { name: /^Строки/, expanded: false }));
    fireEvent.mouseDown(within(page).getByRole("combobox", { name: "Товар, строка 1" }));
    fireEvent.change(within(page).getByRole("combobox", { name: "Товар, строка 1" }), {
      target: { value: "насос" },
    });
    fireEvent.click(
      await screen.findByText(/Насос центробежный Н65 марки 1\/11/, {
        selector: ".ant-select-item-option-content",
      }),
    );
    fireEvent.change(within(page).getByRole("spinbutton", { name: "Количество, строка 1" }), {
      target: { value: "1" },
    });
    fireEvent.click(within(page).getByRole("button", { name: "Создать черновик" }));

    const year = String(new Date().getFullYear());
    expect(
      await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ЗП-${year}-030` }),
    ).toBeVisible();
    expect(screen.getByText("Без цены: 1 строка · Нет ожидаемой даты")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Отправить партнёру" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Изменить" }));
    const edit = await screen.findByRole("dialog");
    const price = within(edit).getByRole("textbox", { name: /^Цена, «Насос центробежный/ });
    // видимые подписи над полями: без них на телефоне «3» и «10000.00» не различить
    expect(within(edit).getByText("Количество", { selector: ".pf-hint" })).toBeVisible();
    expect(within(edit).getByText("Цена", { selector: ".pf-hint" })).toBeVisible();
    fireEvent.change(price, { target: { value: "185000" } });
    fillDate(within(edit).getByLabelText("Ожидаемая дата"), FUTURE);
    fireEvent.click(within(edit).getByRole("button", { name: "Сохранить" }));

    expect(await screen.findByRole("button", { name: "Отправить партнёру" })).toBeVisible();
    expect(screen.queryByText(/Без цены/)).toBeNull();
  });

  it("«Отмена» на странице нового заказа ведёт к заказам, а не на склад (Б-4)", async () => {
    await openStock("supply@demo.example", "orders");
    fireEvent.click(await screen.findByRole("link", { name: "Создать заказ" }));
    await screen.findByRole("heading", { level: 1, name: "Новый заказ партнёру" });
    expect(screen.getByRole("link", { name: "Отмена" })).toHaveAttribute(
      "href",
      "/erp/stock?view=orders",
    );
    expect(screen.getByText(/Без даты и цен заказ партнёру не уйдёт/)).toBeInTheDocument();
  });

  it("черновик с ценой, но без даты: главная кнопка «Указать дату» открывает «Изменить» (Б-4)", async () => {
    await createUnpricedDraft({ price: "185000" });
    const year = String(new Date().getFullYear());
    expect(
      await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ЗП-${year}-030` }),
    ).toBeVisible();
    expect(screen.getByText("Нет ожидаемой даты")).toBeVisible();
    expect(screen.getByText(/Укажите дату — без неё заказ партнёру не уходит/)).toBeVisible();
    expect(screen.queryByText(/Внесите в «Изменить»/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Отправить партнёру" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Указать дату" }));
    const edit = await screen.findByRole("dialog");
    fillDate(within(edit).getByLabelText("Ожидаемая дата"), FUTURE);
    fireEvent.click(within(edit).getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByRole("button", { name: "Отправить партнёру" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Указать дату" })).toBeNull();
  });

  it("«Запросить цену»: строки без цены уходят партнёру, карточка показывает, что запрос отправлен", async () => {
    await createUnpricedDraft();
    const year = String(new Date().getFullYear());
    expect(
      await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ЗП-${year}-030` }),
    ).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Запросить цену" }));
    const dialog = await screen.findByRole("dialog");
    expect(
      await within(dialog).findByText("В запрос войдёт 1 строка без цены."),
    ).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Комментарий партнёру"), {
      target: { value: "Нужна цена до пятницы" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Отправить запрос" }));

    expect(await screen.findByText(/Запрос цены передан .* — ждём ответа\./)).toBeVisible();
    expect(screen.getByText("Без цены: 1 строка · Нет ожидаемой даты")).toBeVisible();
  });

  it("«Запросить цену» без почты: не «передан», а «не отправлено — почта не настроена» со ссылкой на настройки (ФРОНТ-1.6)", async () => {
    await createUnpricedDraft();
    fireEvent.click(await screen.findByRole("button", { name: "Запросить цену" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(await within(dialog).findByLabelText("Комментарий партнёру"), {
      target: { value: "[mail-down]" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Отправить запрос" }));

    expect(
      (await screen.findAllByText(/Запрос цены партнёру: не отправлено — почта не настроена/))
        .length,
    ).toBeGreaterThan(0);
    expect(screen.queryByText("smtp_not_configured")).toBeNull();
    expect(screen.queryByText(/Запрос цены не отправлен/)).toBeNull(); // тост не дублирует плашку карточки
    expect(screen.queryByText(/Запрос цены передан .* — ждём ответа\./)).toBeNull();
    expect(screen.queryByText("Запрос цены передан")).toBeNull();
  });

  it("запрос без сделки: ответ партнёра вносится с экрана заказа (ПАРТНЁР-ЗА-1)", async () => {
    await createUnpricedDraft();
    fireEvent.click(await screen.findByRole("button", { name: "Запросить цену" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(await within(dialog).findByRole("button", { name: "Отправить запрос" }));
    expect(await screen.findByText(/Запрос цены передан .* — ждём ответа\./)).toBeVisible();

    // запрос из заказа не привязан к сделке — журнала расчёта у него нет, ответ вносится здесь
    const log = await screen.findByRole("list", { name: "Запросы цены у партнёров" });
    fireEvent.click(
      await within(log).findByRole("button", {
        name: "Внести ответ партнёра «ООО «Вымышленная Сталь»»",
      }),
    );
    const form = await screen.findByRole("dialog", {
      name: "Ответ партнёра · ООО «Вымышленная Сталь»",
    });
    fireEvent.change(within(form).getByRole("textbox", { name: "Цена за ед., строка 1" }), {
      target: { value: "12,50" },
    });
    await chooseOption(within(form).getByRole("combobox", { name: "Валюта" }), "USD");
    await chooseOption(within(form).getByRole("combobox", { name: "Как пришло" }), "Звонок");
    fireEvent.change(within(form).getByRole("textbox", { name: "От кого" }), {
      target: { value: "Иванов И." },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить ответ" }));

    const result = await within(log).findByRole("list", { name: "Ответ партнёра по строкам" });
    expect(within(result).getByText(/12,50\s*USD/)).toBeVisible();
    // цены ответа легли в строки черновика: плашка «Партнёр ответил … Внесите в «Изменить»» не остаётся
    await waitFor(() => {
      expect(screen.queryByText(/Внесите в «Изменить»/)).not.toBeInTheDocument();
    });
    expect(screen.queryByText("Без цены: 1 строка", { exact: false })).not.toBeInTheDocument();
  });
});

/** СЦ-7 (F): количества от тысячи и дробные идут через общий формат — с разрядами и запятой. */
describe("Склад · количества с разрядами (СЦ-7)", () => {
  it("отгрузка: «в резерве 1 200 из 2 500» — с разрядами", async () => {
    server.use(
      http.get("*/api/v1/erp/stock/reservations", () =>
        HttpResponse.json({
          items: [
            {
              id: "9001",
              product_id: "1",
              product_name: "Насос Н65",
              request: { number: "ПР-2026-099", client: null, path: "/eds/projects/x" },
              line_id: null,
              quantity: 2500,
              shipped_quantity: 1300,
              remaining: 1200,
              status: "active",
              created_at: "2026-11-01T10:00:00+05:00",
              created_by: null,
              tracking: "none",
              units: [],
            },
          ],
        }),
      ),
    );
    await openStock("supply@demo.example", "shipments");
    fireEvent.change(screen.getByRole("searchbox", { name: "Номер проекта" }), {
      target: { value: "ПР-2026-099" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Найти резервы" }));
    expect(await screen.findByText(/^в резерве 1\s200 из 2\s500$/)).toBeVisible();
  });

  it("прослеживаемость: «отгружено 0,5 из 1 500» — с разрядами и запятой", async () => {
    server.use(
      http.get("*/api/v1/erp/stock/trace", () =>
        HttpResponse.json({
          items: [
            {
              id: "7001",
              kind: "lot",
              number: "LOT-BIG",
              expiry_date: null,
              quantity: 1500,
              shipped_quantity: 0.5,
              status: "in_stock",
              product: { id: "1", name: "Смазка", article: "СМ-1" },
              origin: {
                received_at: "2026-11-01T10:00:00+05:00",
                supplier_doc: null,
                order_number: ORDER,
                order_path: ORDER_PATH,
                supplier: "Партнёр",
                manufacturer: null,
                doc_number: null,
                doc_valid_until: null,
                request: null,
              },
              destinations: [],
            },
          ],
        }),
      ),
    );
    signIn("supply@demo.example");
    renderAt("/erp/stock?view=trace&q=LOT-BIG");
    expect(await screen.findByText(/отгружено 0,5 из 1\s500/)).toBeVisible();
  });
});

describe("Склад · ссылка партнёра в Кабинете (ДК-5)", () => {
  async function openOrder(email: string, order: string) {
    signIn(email);
    renderAt(`/erp/stock/${encodeURIComponent(order)}`);
    expect(
      await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${order}` }),
    ).toBeVisible();
  }

  it("снабженец видит, кому из партнёра ушла ссылка на отправленный заказ, и отзывает её одним подтверждением", async () => {
    await openOrder("supply@demo.example", ORDER);
    const heading = await screen.findByRole("heading", { name: "Ссылка партнёра в Кабинете" });
    const card = heading.closest<HTMLElement>(".ant-card");
    if (!card) throw new Error("нет блока ссылки партнёра");
    expect(within(card).getByText("Получатель — d***@steel.example.")).toBeVisible();
    expect(within(card).getByText("Партнёр ещё не открывал.")).toBeVisible();
    expect(screen.queryByText(/Клиент ещё не открывал/)).toBeNull();

    fireEvent.click(within(card).getByRole("button", { name: "Отозвать ссылку" }));
    expect(
      await screen.findByRole("dialog", { name: "Отозвать ссылку на заказ?" }),
    ).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Отозвать" }));
    expect(
      await within(card).findByText(/Ссылка отозвана: партнёр по ней ничего не откроет/),
    ).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Отозвать ссылку" })).toBeNull();
  });
});

describe("Склад · карточка заказа: переход между заказами", () => {
  it("начатая правка одного заказа не переезжает в другой", async () => {
    patchOrderMock(ORDER, {
      status: "draft",
      sentAt: null,
      sentTo: null,
      confirmedAt: null,
      expectedDate: FUTURE,
    });
    const other = seedDraftOrder();
    patchOrderMock(other, { note: "Примечание второго заказа" });
    const otherPath = `/erp/stock/${encodeURIComponent(other)}`;
    signIn("supply@demo.example");
    // второй заказ уже открывали: он в кэше, и при переходе карточка не уходит в скелетон
    const { router } = renderAt(otherPath);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${other}` });
    await router.navigate(ORDER_PATH);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` });
    fireEvent.click(screen.getByRole("button", { name: "Изменить" }));
    const edit = await screen.findByRole("dialog");
    fireEvent.change(within(edit).getByLabelText("Внутреннее примечание"), {
      target: { value: "Набрано в первом заказе" },
    });
    await router.navigate(otherPath);
    await screen.findByRole("heading", { level: 1, name: `Заказ партнёру ${other}` });
    await waitFor(() => {
      expect(screen.queryByDisplayValue("Набрано в первом заказе")).toBeNull();
    });
  });
});

describe("Склад · ссылка только тому, кто откроет (WAY-TAILS-1)", () => {
  it("без раздела «Расчёт» номер заявки — текст, а вместо кнопки названо, кто открывает", async () => {
    const path = `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}`;
    patchOrderMock(ORDER, {
      readyToShip: [{ number: "ЗВ-2026-097", path, wait: "quote", can_ship: false, who: [] }],
    });
    signIn("supply@demo.example");
    const session = readSession();
    const me = session ? buildMe(session) : undefined;
    if (!me) throw new Error("no session");
    const resources: Record<string, string> = { ...me.resources };
    delete resources["erp.calc"];
    server.use(
      http.get("*/me", () => HttpResponse.json({ ...me, resources })),
      // the shared mock answers by the session roles, so the narrowed viewer is answered here
      http.get("*/me/capability-holders", () =>
        HttpResponse.json({ known: true, items: [{ id: "7", name: "Вера Расчётова" }] }),
      ),
    );
    renderAt(ORDER_PATH);

    const note = await screen.findByTestId("order-ready-to-ship");
    expect(await within(note).findByTestId("ref-who")).toHaveTextContent(
      "Это могут: Вера Расчётова",
    );
    expect(within(note).queryByRole("link")).toBeNull();
    expect(screen.queryAllByRole("link", { name: /^ЗВ-/ })).toHaveLength(0);
  });

  it("в списке заказов «Заявки и проекты» без этих разделов — номера текстом, не ссылками", async () => {
    signIn("supply@demo.example");
    const session = readSession();
    const me = session ? buildMe(session) : undefined;
    if (!me) throw new Error("no session");
    const resources: Record<string, string> = { ...me.resources };
    delete resources["erp.calc"];
    delete resources["eds.projects"];
    server.use(http.get("*/me", () => HttpResponse.json({ ...me, resources })));
    renderAt("/erp/stock?view=orders");

    const table = within(await screen.findByRole("table", { name: "Заказы партнёрам" }));
    expect((await table.findAllByText(/^(ЗВ|ПР)-\d/)).length).toBeGreaterThan(0);
    expect(table.queryAllByRole("link", { name: /^(ЗВ|ПР)-\d/ })).toHaveLength(0);
  });
});
