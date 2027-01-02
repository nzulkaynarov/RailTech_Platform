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
  it("сначала выбор типа: ни строк, ни «Создать…»; у регистратора — выход во «Входящие»", async () => {
    signIn("registrar@demo.example");
    renderAt(PAGE);
    expect(await screen.findByText("Тип файла не определён")).toBeVisible();
    expect(screen.getByRole("button", { name: "Прайс" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Заявка клиента" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /Создать (карточки|заявку)/ })).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByRole("link", { name: "Открыть регистрацию входящего" })).toHaveAttribute(
      "href",
      "/eds/register",
    );
    expect(await screen.findByRole("button", { name: "Отменить импорт" })).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Прайс" }));
    await waitFor(() => {
      expect(screen.queryByText("Тип файла не определён")).toBeNull();
    });
  });

  it("без права регистрировать входящие — прямо сказано, что другое не обрабатывается", async () => {
    signIn("supply@demo.example");
    renderAt(PAGE);
    expect(
      await screen.findByText("Другие документы через импорт не загружаются.", {}, SLOW),
    ).toBeVisible();
    expect(screen.queryByRole("link", { name: "Открыть регистрацию входящего" })).toBeNull();
  });
});
