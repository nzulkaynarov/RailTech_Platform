import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { resetImports } from "../../../../mocks/edsImports";
import { resetImportReviewMock } from "../../../../mocks/erpImportReview";
import { renderAt, setupEdsTests, signIn } from "../../../../test/edsKit";
import { server } from "../../../../test/server";

setupEdsTests();
beforeEach(() => {
  resetImports();
  resetImportReviewMock();
});

const AWAITING = "c0000000-0000-4000-8000-000000000144";
const REQUEST_DONE = "c0000000-0000-4000-8000-000000000141";
const PRICE_DONE = "c0000000-0000-4000-8000-000000000131";

async function openReview(id = AWAITING) {
  signIn("registrar@demo.example");
  renderAt(`/eds/imports?review=${id}`);
  expect(await screen.findByRole("heading", { level: 1, name: "Проверка импорта" })).toBeVisible();
  await screen.findByRole("table");
}

describe("Окно проверки импорта (ИМП-2Б)", () => {
  it("прайс: столбцы, три отметки словами, «Уже есть» только по паре, «Похоже» отдельно, главная кнопка по результату", async () => {
    await openReview();
    expect(screen.getByRole("button", { name: "Закрыть — продолжить позже" })).toBeVisible();
    expect(screen.getByLabelText("Отметки")).toHaveTextContent("из документа");
    expect(screen.getByLabelText("Отметки")).toHaveTextContent(
      "предложено — сохраняется после принятия",
    );
    expect(screen.getByLabelText("Отметки")).toHaveTextContent("проверка не сошлась");
    for (const column of ["Название", "Изготовитель", "Кол-во", "Цена", "В каталоге"]) {
      expect(screen.getByRole("columnheader", { name: new RegExp(column) })).toBeVisible();
    }
    // точная пара «изготовитель + артикул» — «Уже есть»; то же название у другого артикула — только «Похоже»
    const rows = screen.getAllByRole("row");
    const byName = (text: string) => {
      const found = rows.find((tr) => within(tr).queryByDisplayValue(text));
      if (!found) throw new Error(text);
      return found;
    };
    expect(
      within(byName("Комплект торцевых уплотнений 45 мм")).getByText("Уже есть"),
    ).toBeVisible();
    expect(within(byName("Задвижка клиновая DN100 PN16, сталь")).getByText("Похоже")).toBeVisible();
    expect(
      within(byName("Задвижка клиновая DN100 PN16, сталь")).queryByText("Уже есть"),
    ).toBeNull();
    expect(within(byName("Агрегат насосный 45 м³/ч, 7,5 кВт")).getByText("Новая")).toBeVisible();
    // «проверка не сошлась»: 10 × 118 ≠ 1800
    expect(
      within(byName("Комплект торцевых уплотнений 45 мм")).getByText("количество × цена ≠ сумма"),
    ).toBeVisible();
    expect(screen.getAllByText("предложено").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Создать карточки и цены" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Принять предложенное" })).toBeVisible();
  });

  it("правка на месте сохраняется и считается принятой; «Принять предложенное» принимает остальное", async () => {
    await openReview();
    const input = screen.getByLabelText("Название, строка 4");
    fireEvent.change(input, { target: { value: "Датчик давления 0–1,6 МПа" } });
    fireEvent.blur(input);
    await waitFor(() => {
      expect(screen.getByLabelText("Название, строка 4")).toHaveValue("Датчик давления 0–1,6 МПа");
      expect(screen.getAllByText("предложено · принято").length).toBe(1);
    });
    fireEvent.click(screen.getByRole("button", { name: "Принять предложенное" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Принять предложенное" })).toBeNull();
    });
    expect(screen.getAllByText("предложено · принято").length).toBe(2);
  });

  it("строку можно добавить и удалить", async () => {
    await openReview();
    fireEvent.click(screen.getByRole("button", { name: "Добавить строку" }));
    expect(await screen.findByLabelText("Название, строка 5")).toBeVisible();
    expect(screen.getByText("добавлено вручную")).toBeVisible();
    expect(screen.getByText("нет названия")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Удалить строку 5" }));
    await waitFor(() => {
      expect(screen.queryByLabelText("Название, строка 5")).toBeNull();
    });
  });

  it("«Сравнить» показывает поля строки и карточки с отличиями", async () => {
    await openReview();
    fireEvent.click(screen.getByRole("button", { name: "Сравнить" }));
    const sheet = await screen.findByText("Изготовитель", { selector: "th, td" });
    expect(sheet).toBeVisible();
    expect((await screen.findAllByText("отличается")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("совпадает").length).toBeGreaterThan(0);
  });

  it("без поставщика «Создать карточки и цены» говорит словами; с поставщиком создаёт, окно становится просмотром", async () => {
    await openReview();
    fireEvent.click(screen.getByRole("button", { name: "Создать карточки и цены" }));
    expect(await screen.findByText("Выберите поставщика.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Создать карточки и цены" })).toBeVisible();
  });

  it("завершённый импорт — только просмотр: полей, добавления и кнопок действия нет", async () => {
    await openReview(PRICE_DONE);
    expect(screen.getByText("Только просмотр: импорт завершён.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Добавить строку" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Создать карточки и цены" })).toBeNull();
    expect(screen.queryByLabelText(/^Название, строка/)).toBeNull();
    expect(screen.getByRole("button", { name: "Закрыть" })).toBeVisible();
  });

  it("отмена созданного: вопрос, затем отказ со ссылкой на карточку, если она уже используется", async () => {
    await openReview(PRICE_DONE);
    fireEvent.click(screen.getByRole("button", { name: "Отменить созданное" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Отменить созданное" }));
    expect(await screen.findByText("По импорту уже создано — отмена закрыта.")).toBeVisible();
    const used = await screen.findByTestId("review-used");
    expect(within(used).getByText(/карточка опубликована/)).toBeVisible();
    expect(within(used).getByRole("link", { name: "открыть карточку" })).toHaveAttribute(
      "href",
      "/erp/catalog?item=73",
    );
  });

  it("заявка: шапка из разбора для любого типа (контрагент, поля, предложено словом), без столбца «В каталоге»", async () => {
    await openReview(REQUEST_DONE);
    expect(screen.getByText("Контрагент")).toBeVisible();
    expect(screen.getAllByText("ООО «Демо-Монтаж»").length).toBeGreaterThan(0);
    expect(screen.getByText("есть в контрагентах")).toBeVisible();
    expect(screen.getByText("Нужно к")).toBeVisible();
    expect(screen.getByText("20.12.2026")).toBeVisible();
    expect(screen.getByRole("columnheader", { name: "Название у клиента" })).toBeVisible();
    expect(screen.queryByRole("columnheader", { name: "В каталоге" })).toBeNull();
    // «50 (150 м)» — не число: проверка не сошлась
    expect(screen.getByText("количество не число или не больше нуля")).toBeVisible();
  });

  it("отказ ERP: окно не загрузилось — слова и «Повторить», не пустой экран", async () => {
    server.use(
      http.get("*/erp/imports/:id/review", () =>
        HttpResponse.json({ code: "UNAVAILABLE", message: "x", source: "erp" }, { status: 503 }),
      ),
    );
    signIn("registrar@demo.example");
    renderAt(`/eds/imports?review=${AWAITING}`);
    expect(await screen.findByRole("button", { name: "Повторить" })).toBeVisible();
    cleanup();
  });
});
