import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { resetImports } from "../../../../mocks/edsImports";
import { resetImportReviewMock } from "../../../../mocks/erpImportReview";
import { renderAt, setupEdsTests, signIn } from "../../../../test/edsKit";

setupEdsTests();
const SLOW = { timeout: 8000 };
beforeEach(() => {
  resetImports();
  resetImportReviewMock();
});

const PAGE = "/eds/imports?review=c0000000-0000-4000-8000-000000000170";

describe("проверка импорта: тип не определён (IMPORT-TRUE-1)", () => {
  it("у кого нет права на тип — ни строк, ни кнопок: кто выбирает; регистратору — выход во «Входящие»", async () => {
    signIn("registrar@demo.example");
    renderAt(PAGE);
    expect(await screen.findByText("Тип файла не определён", {}, SLOW)).toBeVisible();
    expect(screen.getByTestId("unknown-type-who")).toHaveTextContent(
      "Тип этого файла выбирают: Снабжение Демо.",
    );
    expect(screen.queryByRole("button", { name: "Прайс" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Заявка клиента" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Создать (карточки|заявку)/ })).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByRole("link", { name: "Открыть регистрацию входящего" })).toHaveAttribute(
      "href",
      "/eds/register",
    );
    expect(await screen.findByRole("button", { name: "Отменить импорт" })).toBeVisible();
  });

  it("снабжению — его типы без «Справочника»; выбор читает файл; другое не загружается", async () => {
    signIn("supply@demo.example");
    renderAt(PAGE);
    const price = await screen.findByRole("button", { name: "Прайс" }, SLOW);
    expect(screen.getByRole("button", { name: "Заявка клиента" })).toBeVisible();
    expect(screen.queryByRole("button", { name: /Справочник/ })).toBeNull();
    expect(screen.queryByTestId("unknown-type-who")).toBeNull();
    expect(screen.getByText("Другие документы через импорт не загружаются.")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Открыть регистрацию входящего" })).toBeNull();

    fireEvent.click(price);
    await waitFor(() => {
      expect(screen.queryByText("Тип файла не определён")).toBeNull();
    });
  });
});
