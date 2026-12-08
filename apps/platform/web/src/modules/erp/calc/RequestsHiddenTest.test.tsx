import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";
import { expectHint, profileLoaded, setShowTest } from "../../../test/hiddenHint";
import { server } from "../../../test/server";

setupCalcTests();

function emptyRequests() {
  server.use(
    http.get("*/api/v1/erp/calc/requests", () =>
      HttpResponse.json({ items: [], total: 0, offset: 0, limit: 25 }),
    ),
  );
}

describe("Заявки: пустой список и скрытые тестовые компании", () => {
  it.each([
    [false, true],
    [true, false],
  ])("«Показывать тестовые» = %s: подсказка есть = %s", async (showTest, hint) => {
    setShowTest(showTest);
    emptyRequests();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt("/erp/requests");
    expect(await screen.findByText("Открытых заявок нет")).toBeVisible();
    expect(screen.queryByText("Ваших заданий на расчёт нет")).toBeNull();
    await expectHint(hint, loaded);
  });

  it("«Мои» без заявок — подсказка тоже есть", async () => {
    setShowTest(false);
    emptyRequests();
    signIn("director@demo.example");
    renderAt("/erp/requests?mine=1");
    expect(await screen.findByText("Ваших заданий на расчёт нет")).toBeVisible();
    await expectHint(true, Promise.resolve());
  });

  it("пустой поиск — причина в запросе, подсказки нет", async () => {
    setShowTest(false);
    emptyRequests();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt("/erp/requests?q=zzz");
    expect(await screen.findByText("Ничего не нашлось")).toBeVisible();
    await expectHint(false, loaded);
  });
});
