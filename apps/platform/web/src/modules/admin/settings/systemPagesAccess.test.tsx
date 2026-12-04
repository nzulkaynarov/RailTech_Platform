import { screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { usePanelsStore } from "../../../app/shell/panelsStore";
import { endSession } from "../../../mocks/mockSession";
import i18n from "../../../shared/i18n";
import { renderApp, signInAs } from "../../../test/renderApp";
import { setViewportWidth } from "../../../test/viewport";

beforeEach(() => {
  window.localStorage.clear();
  usePanelsStore.setState({ entries: {} });
  setViewportWidth(1440);
  void i18n.changeLanguage("ru");
});
afterEach(() => {
  endSession();
});

// Права, случай C: страницы раздела `admin.system` по прямому адресу открываются только тем, кому их показывает меню.
describe("Страницы Настроек раздела admin.system · прямой адрес", () => {
  it.each(["/admin/telegram", "/admin/mail", "/admin/integrations", "/admin/exports"])(
    "директору %s — «Нет доступа»",
    async (path) => {
      signInAs("director@demo.example");
      renderApp(path);
      expect(await screen.findByRole("heading", { level: 1, name: "Нет доступа" })).toBeVisible();
    },
  );

  it("администратору страница открывается", async () => {
    signInAs("admin@demo.example");
    renderApp("/admin/mail");
    expect(screen.queryByRole("heading", { level: 1, name: "Нет доступа" })).toBeNull();
    expect(await screen.findByRole("heading", { level: 1 })).toBeVisible();
  });
});
