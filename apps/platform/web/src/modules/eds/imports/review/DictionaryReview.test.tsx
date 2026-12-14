import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { resetImports } from "../../../../mocks/edsImports";
import { DICTIONARY_IMPORT, resetImportReviewMock } from "../../../../mocks/erpImportReview";
import { renderAt, setupEdsTests, signIn } from "../../../../test/edsKit";

setupEdsTests();
beforeEach(() => {
  resetImports();
  resetImportReviewMock();
});

const PAGE = `/eds/imports?review=${DICTIONARY_IMPORT}`;

describe("Справочник в окне проверки (IMPORT-DICT-1)", () => {
  it("вид выбирается в окне; проверка до записи называет «Добавится, изменится, без изменений» и «было → стало»", async () => {
    signIn("admin@demo.example");
    renderAt(PAGE);
    const select = await screen.findByLabelText("Справочник");
    fireEvent.mouseDown(select);
    fireEvent.click(await screen.findByTitle("Страны"));
    const summary = await screen.findByText(/Добавится 1, изменится 1, без изменений 1\./);
    expect(summary).toBeInTheDocument();
    expect(screen.getByText("Проверка — ничего не записано.")).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(
      within(table).getByText("Название (рус.): Казахстан → Казахстан (РК)"),
    ).toBeInTheDocument();
    expect(within(table).getByText("Название (рус.): Киргизия")).toBeInTheDocument();
    // ничего не записано: итога записи ещё нет
    expect(screen.queryByText("Итог.")).toBeNull();
  });

  it("«Записать» идёт фоновой задачей; итог тот же, что в проверке; повторного запуска нет", async () => {
    signIn("admin@demo.example");
    renderAt(PAGE);
    fireEvent.mouseDown(await screen.findByLabelText("Справочник"));
    fireEvent.click(await screen.findByTitle("Страны"));
    await screen.findByText(/Добавится 1, изменится 1, без изменений 1\./);
    const write = screen.getByRole("button", { name: "Записать" });
    await waitFor(() => {
      expect(write).toBeEnabled();
    });
    fireEvent.click(write);
    await screen.findByText("Итог.");
    expect(screen.getByText(/Добавится 1, изменится 1, без изменений 1\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Записать" })).toBeNull();
  });
});
