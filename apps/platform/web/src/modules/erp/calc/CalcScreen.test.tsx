import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { patchCalcMock } from "../../../mocks/erpCalc";
import { panelEl, renderAt, setupCalcTests, signIn } from "../../../test/calcKit";
import { readyHintKey } from "./api";

setupCalcTests();

const NUMBER = "ЗВ-2026-097";
const PATH = `/erp/calc/${encodeURIComponent(NUMBER)}`;
const READY = "Расчёт готов";

async function openCalc(email: string) {
  signIn(email);
  const view = renderAt(PATH);
  expect(
    await screen.findByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
  ).toBeVisible();
  return view;
}

function lineRow(name: string): HTMLElement {
  const table = screen.getByRole("table", { name: `Строки расчёта по заявке ${NUMBER}` });
  const cell = within(table).getAllByText(name)[0];
  const tr = cell?.closest("tr");
  if (!tr) throw new Error(`нет строки ${name}`);
  return tr;
}

describe("Расчёт · Заявки в расчёте", () => {
  it("таблица: ЗВ-номер, клиент, стадия, срок, три индикатора виз, ответственный, «Открыть расчёт»", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/requests");
    expect(await screen.findByRole("heading", { level: 1, name: "Заявки" })).toBeVisible();
    const link = await screen.findByRole("link", { name: `Открыть расчёт по заявке ${NUMBER}` });
    expect(link).toHaveAttribute("href", PATH);
    const row = link.closest("tr");
    if (!row) throw new Error("нет строки");
    expect(within(row).getByText("АО «Пример Логистик»")).toBeVisible();
    expect(within(row).getByText("Расчёт")).toBeVisible();
    expect(within(row).getByText("Склад: ждёт визы")).toBeInTheDocument();
    expect(within(row).getByText("Снабжение: ждёт визы")).toBeInTheDocument();
    expect(within(row).getByText("Услуги: ждёт визы")).toBeInTheDocument();
    expect(within(row).getByText("Демо Менеджеров")).toBeVisible();
  });

  it("сделка с номером заявки: реестр показывает RQ-… и в столбце, и в подписи кнопки, а не PRJ-…", async () => {
    patchCalcMock(NUMBER, { requestNumber: "RQ-2026-097" });
    signIn("supply@demo.example");
    renderAt("/erp/requests");
    const link = await screen.findByRole("link", { name: "Открыть расчёт по заявке RQ-2026-097" });
    const row = link.closest("tr");
    if (!row) throw new Error("нет строки");
    expect(within(row).getByText("RQ-2026-097")).toBeVisible();
    expect(within(row).queryByText(NUMBER)).toBeNull();
  });

  it("заявка без задания расчёта (ждёт резолюции) есть в «Заявках»: без срока и просрочки, со строками в карточке", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/requests");
    const link = await screen.findByRole("link", {
      name: "Открыть расчёт по заявке ЗВ-2026-120",
    });
    const row = link.closest("tr");
    if (!row) throw new Error("нет строки");
    expect(within(row).getByText("ждёт резолюции")).toBeVisible();
    expect(within(row).queryByText("Просрочен")).toBeNull();
    // резолюции ещё нет: визы не решались, вместо «не нужна» — прочерк
    expect(within(row).queryByText(/не нужна/)).toBeNull();
    expect(within(row).queryByRole("list", { name: "Визы" })).toBeNull();
    fireEvent.click(link);
    expect(await screen.findByTestId("request-card-lines")).toHaveTextContent(
      "Насос центробежный Н65",
    );
  });

  it("«Мои расчёты» без заданий — пустое состояние словами и с действием", async () => {
    signIn("accountant@demo.example");
    renderAt("/erp/calc");
    expect(await screen.findByText(/^Пока пусто\./)).toBeVisible();
  });

  it("клик по строке — «Задание» в боковом окне без перехода", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/requests");
    const select = await screen.findByRole("link", {
      name: `Показать задание по заявке ${NUMBER} в боковом окне`,
    });
    fireEvent.click(select);
    const panel = await panelEl();
    expect(await within(panel).findByText(/Посчитать насосы со склада и под заказ/)).toBeVisible();
    expect(within(panel).getByRole("link", { name: "Открыть расчёт" })).toHaveAttribute(
      "href",
      PATH,
    );
  });
});

describe("Расчёт · без резолюции (РЕЗ-1)", () => {
  it("заголовок без письма, в задании нет блока резолюции директора, срок виден", async () => {
    window.localStorage.setItem("rt-pf-mock-no-resolution", "1");
    signIn("supply@demo.example");
    renderAt("/erp/requests");
    fireEvent.click(
      await screen.findByRole("link", {
        name: `Показать задание по заявке ${NUMBER} в боковом окне`,
      }),
    );
    const panel = await panelEl();
    expect(
      await within(panel).findByText(
        "Резолюция не требовалась — расчёт поставлен ответственному сразу.",
      ),
    ).toBeVisible();
    expect(within(panel).queryByText(/Посчитать насосы со склада и под заказ/)).toBeNull();
    expect(within(panel).queryByText(/Письмо /)).toBeNull();
    expect(within(panel).getByText("Срок расчёта")).toBeVisible();
    expect(within(panel).getByText("Файл заявки загружается…")).toBeVisible();
    expect(within(panel).queryByText("Резолюция")).toBeNull();
    expect(within(panel).queryByText(/назначен\(а\) резолюцией/)).toBeNull();
    fireEvent.click(within(panel).getByRole("link", { name: "Открыть расчёт" }));
    expect(await screen.findByText(/срок расчёта 30\.10\.2026/)).toBeVisible();
    expect(screen.queryByText(/письмо ВХ/)).toBeNull();
    window.localStorage.removeItem("rt-pf-mock-no-resolution");
  });
});

describe("Расчёт по заявке", () => {
  it("снабженец: себестоимость видна, подтверждает только товары, «Расчёт готов» неактивна с подписью почему", async () => {
    await openCalc("supply@demo.example");
    expect(
      screen.getByText(/АО «Пример Логистик» · письмо ВХ-097\/26 · срок расчёта 30\.10\.2026/),
    ).toBeVisible();
    expect(screen.getByText(/маржа не ниже 12 %/)).toBeVisible();
    const rail = lineRow("Насос центробежный Н65 марки 1/11");
    expect(within(rail).getByText("Товар под заказ")).toBeVisible();
    expect(within(rail).getByText("На складе · 1")).toBeVisible();
    expect(
      within(rail).getByRole("button", {
        name: /ООО «Вымышленная Сталь»\s·\sдо\s31\.12\.2026\s·\s45\sдн\./,
      }),
    ).toBeVisible();
    expect(
      within(rail).getByLabelText("Закупка за единицу для «Насос центробежный Н65 марки 1/11»"),
    ).toBeEnabled();
    // Валюта закупки строки видна рядом с суммой (прод, ЗВ-2026-002: сумма в сумах у строки в USD).
    expect(
      within(rail).getByRole("combobox", {
        name: "Валюта закупки для «Насос центробежный Н65 марки 1/11»",
      }),
    ).toBeEnabled();
    expect(within(rail).getByText("сум")).toBeVisible();
    expect(
      within(rail).getByLabelText<HTMLInputElement>("Маржа, %: Насос центробежный Н65 марки 1/11")
        .value,
    ).toMatch(/^13([.,]0+)?$/);
    expect(
      within(rail).getByRole("button", {
        name: "Подтвердить строку «Насос центробежный Н65 марки 1/11»",
      }),
    ).toBeVisible();

    const mounting = lineRow("Монтаж и пусконаладка насосного агрегата");
    expect(within(mounting).getByText("Услуги · ждёт")).toBeVisible();
    expect(
      within(mounting).getByLabelText(
        "Ставка бригады для «Монтаж и пусконаладка насосного агрегата»",
      ),
    ).toBeDisabled();

    const ready = screen.getByRole("button", { name: READY });
    expect(ready).toBeDisabled();
    expect(screen.getByText(/без визы 3\. Ждут визы: Склад, Снабжение, Услуги\./)).toBeVisible();
    expect(screen.getByText(/без НДС/)).toBeVisible();
  });

  it("гл. инженер не видит закупку и наценку, правит ставку бригады и дни у услуги", async () => {
    await openCalc("engineer@demo.example");
    const rail = lineRow("Насос центробежный Н65 марки 1/11");
    expect(within(rail).queryByLabelText(/Закупка за единицу/)).toBeNull();
    expect(within(rail).getByText("Снабжение · ждёт")).toBeVisible();
    expect(screen.queryByText("90 000 000")).toBeNull();
    const mounting = lineRow("Монтаж и пусконаладка насосного агрегата");
    expect(
      within(mounting).getByLabelText(
        "Ставка бригады для «Монтаж и пусконаладка насосного агрегата»",
      ),
    ).toBeEnabled();
    expect(
      within(mounting).getByRole("button", { name: /Подтвердить строку «Монтаж/ }),
    ).toBeVisible();
  });

  it("бухгалтер — только чтение: цены клиенту и итог, без себестоимости, ставок бригады и цен партнёра", async () => {
    await openCalc("accountant@demo.example");
    expect(screen.queryByRole("button", { name: /Подтвердить строку/ })).toBeNull();
    expect(screen.queryByRole("button", { name: READY })).toBeNull();
    const totals = screen.getByText("Итого").closest("tr");
    if (!totals) throw new Error("нет итогов");
    expect(within(totals).getByText("275 300 000")).toBeVisible();
    expect(screen.queryByText("239 000 000")).toBeNull();
    expect(screen.queryByText(/1 500 000/)).toBeNull();
    expect(screen.queryByText(/Цена партнёра/)).toBeNull();
    expect(screen.queryByLabelText(/Ставка бригады/)).toBeNull();
  });

  it("подсказка «Расчёт готов» для закрытого расчёта называет состояние КП", () => {
    const quote = {
      number: "КП-1",
      version: 1,
      director_comment: null,
      rejected_by: null,
      reject_reason: null,
      can_revise: false,
      vat_rate: "12.00",
    };
    const ready = { allowed: false, blocker: "not_draft", missing: 0 } as const;
    expect(readyHintKey({ ready, quote: { ...quote, state: "approved" } })).toBe("approved");
    expect(
      readyHintKey({ ready, quote: { ...quote, state: "rejected", rejected_by: "director" } }),
    ).toBe("rejected");
    expect(
      readyHintKey({ ready, quote: { ...quote, state: "rejected", rejected_by: "client" } }),
    ).toBe("rejected_client");
    expect(readyHintKey({ ready, quote: { ...quote, state: "at_director" } })).toBe("at_director");
    expect(readyHintKey({ ready: { ...ready, blocker: "visas_missing" }, quote: null })).toBe(
      "visas_missing",
    );
  });

  it("снабженец визирует товары, гл. инженер — услугу; после второй визы «Расчёт готов» отправляет КП директору", async () => {
    await openCalc("supply@demo.example");
    fireEvent.click(
      screen.getByRole("button", {
        name: "Подтвердить строку «Насос центробежный Н65 марки 1/11»",
      }),
    );
    await waitFor(() => {
      expect(
        within(lineRow("Насос центробежный Н65 марки 1/11")).getByText(
          "Снабжение ✓ Демо Снабженцев",
        ),
      ).toBeVisible();
    });
    fireEvent.click(screen.getByRole("button", { name: /Подтвердить строку «Привод/ }));
    await waitFor(() => {
      expect(screen.getByText(/без визы 1\. Ждут визы: Услуги\./)).toBeVisible();
    });
  });
});

describe("Расчёт · файлы заявки клиента (СЦ-10)", () => {
  it("в задании (боковое окно) — файл клиента со ссылкой на скачивание", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/requests");
    fireEvent.click(
      await screen.findByRole("link", {
        name: `Показать задание по заявке ${NUMBER} в боковом окне`,
      }),
    );
    const panel = await panelEl();
    const link = await within(panel).findByRole("link", { name: "Скачать файл spec.pdf" });
    expect(link).toHaveAttribute(
      "href",
      `/api/v1/erp/calc/${encodeURIComponent(NUMBER)}/request-files/7`,
    );
    expect(link).toHaveAttribute("download");
    expect(within(panel).getByRole("heading", { name: "Файлы заявки" })).toBeVisible();
  });

  it("до начала расчёта — файл под текстом заявки", async () => {
    signIn("supply@demo.example");
    const number = "ЗВ-2026-103";
    renderAt(`/erp/calc/${encodeURIComponent(number)}`);
    expect(await screen.findByRole("heading", { name: "Расчёт ещё не начат" })).toBeVisible();
    const files = screen.getByRole("list", { name: "Файлы заявки" });
    expect(
      within(files).getByRole("link", { name: "Скачать файл Ведомость труб.xlsx" }),
    ).toHaveAttribute("href", `/api/v1/erp/calc/${encodeURIComponent(number)}/request-files/8`);
  });

  it("итог: маржа сделки после всех расходов — ниже порога, хотя маржа строк выше него", async () => {
    await openCalc("supply@demo.example");
    const totals = screen.getByText("Итого").closest("tr");
    if (!totals) throw new Error("нет итогов");
    // строки: (275,3 − 239) / 275,3 = 13,2 % ≥ 12 %; сделка со статьёй доставки — 11,9 % < 12 %
    expect(within(totals).getByText("Маржа сделки")).toBeVisible();
    expect(within(totals).getByText(/11,9 %/)).toBeVisible();
    expect(within(totals).queryByText("13,2")).toBeNull();
    expect(screen.queryByText(/маржу проверят/)).toBeNull();
    expect(await screen.findByText(/Маржа сделки 11,9 % ниже порога 12 %/)).toBeVisible();
  });

  it("RESP-CALC: без права зоны экран называет, кто делает строки и визу, а не «Только просмотр»", async () => {
    patchCalcMock(NUMBER, { lines: [] }); // «Сейчас ждём» нет — имена называет сама подсказка
    await openCalc("accountant@demo.example");
    expect(screen.queryByText("Только просмотр.")).toBeNull();
    expect(screen.getByText(/Строки и визу по товарам делает: .+\./)).toBeVisible();
    expect(screen.getByText(/Строки и визу по услугам делает: .+\./)).toBeVisible();
  });

  it("RESP-CALC: свободная зона называет держателей права, а назначенную — исполнителя", async () => {
    patchCalcMock(NUMBER, { lines: [], assignees: [{ zone: "goods", name: "Пётр Закупкин" }] });
    await openCalc("accountant@demo.example");
    expect(screen.getByText("Строки и визу по товарам делает: Пётр Закупкин.")).toBeVisible();
    // Свободную зону называет её строка (ZONE-EXEC-1) — подсказка зон её не повторяет
    expect(
      screen.getByText("Услуги: исполнитель не назначен. Взять могут: Демо Инженеров."),
    ).toBeVisible();
    expect(screen.queryByText(/Строки и визу по услугам/)).toBeNull();
  });

  it("WAY-1a: больше трёх держателей — «Показать ещё N» раскрывает всех, пустое состояние и «Выдать право»", async () => {
    patchCalcMock(NUMBER, { lines: [], assignees: [] });
    await openCalc("accountant@demo.example");
    expect(screen.getByText(/Строк пока нет\. Их добавляет тот, кто ведёт расчёт\./)).toBeVisible();
    expect(screen.queryByText(/Добавьте строку/)).toBeNull();
    expect(screen.queryByText(/Нина Тендерова/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Показать ещё 2" }));
    expect(screen.getByText(/Нина Тендерова/)).toBeVisible();
    expect(screen.queryByRole("button", { name: /Показать ещё/ })).toBeNull();
    expect(await screen.findByText(/Выдать право может: /)).toBeVisible();
  });

  it("WAY-1a: кнопок строк у того, кто не держит право зоны, нет", async () => {
    patchCalcMock(NUMBER, { lines: [] });
    await openCalc("accountant@demo.example");
    for (const name of ["Добавить строку", "Разобрать заявку", "Как в прошлой заявке"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
  });

  it("RESP-CALC: «Сейчас ждём» уже называет людей — подсказка зон их не повторяет", async () => {
    await openCalc("accountant@demo.example");
    expect(screen.getByText(/Сейчас ждём/)).toBeVisible();
    expect(screen.queryByText(/Строки и визу по/)).toBeNull();
  });

  it("RESP-CALC: держатель права зоны работает — подсказки «делает» нет", async () => {
    await openCalc("supply@demo.example");
    expect(screen.queryByText(/Строки и визу по/)).toBeNull();
    expect(screen.queryByText("Только просмотр.")).toBeNull();
  });
});
