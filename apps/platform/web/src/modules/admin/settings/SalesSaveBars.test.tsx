import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { readCompanyMock, resetCompanyMock } from "../../../mocks/fixtures/company";
import { endSession } from "../../../mocks/mockSession";
import i18n from "../../../shared/i18n";
import { chooseOption } from "../../../test/fields";
import { renderApp, signInAs } from "../../../test/renderApp";
import { setViewportWidth } from "../../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  resetCompanyMock();
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  endSession();
});

describe("Настройки · Продажи: у каждой карточки свой бар сохранения (QUOTE-V2-CLIENT)", () => {
  it("правка в двух карточках: «Сохранить правило» сохраняет своё, чужая правка остаётся и сохраняется своей кнопкой", async () => {
    signInAs("director@demo.example");
    renderApp("/admin/sales");
    const margin = await screen.findByLabelText("Минимальная маржа, %");
    const before = readCompanyMock().quote.min_margin_percent;

    // правим обе карточки: «Продажи» (маржа) и «Заявки» (резолюция)
    fireEvent.change(margin, { target: { value: "7" } });
    await chooseOption(screen.getByLabelText("Резолюция перед расчётом"), "Не нужна");

    const saveRule = await screen.findByRole("button", { name: "Сохранить правило" });
    const saveTerms = await screen.findByRole("button", { name: "Сохранить условия" });
    // оба бара доступны сразу, каждый в своей карточке
    expect(saveRule).toBeVisible();
    expect(saveTerms).toBeVisible();
    expect(saveRule.closest("form")).not.toBe(saveTerms.closest("form"));

    fireEvent.click(saveRule);
    expect(await screen.findByText("Сохранено")).toBeInTheDocument();
    expect(readCompanyMock().quote.request_resolution).toBe("never");
    // чужая правка не потеряна и не сохранена за неё
    expect(readCompanyMock().quote.min_margin_percent).toBe(before);
    expect(screen.getByLabelText("Минимальная маржа, %")).toHaveDisplayValue(/^7/);
    expect(await screen.findByRole("button", { name: "Сохранить условия" })).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Сохранить условия" }));
    await waitFor(() => {
      expect(readCompanyMock().quote.min_margin_percent).toBe("7");
    });
    expect(readCompanyMock().quote.request_resolution).toBe("never");
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Сохранить условия" })).toBeNull();
    });
    expect(within(document.body).queryByRole("button", { name: "Сохранить правило" })).toBeNull();
  });
});
