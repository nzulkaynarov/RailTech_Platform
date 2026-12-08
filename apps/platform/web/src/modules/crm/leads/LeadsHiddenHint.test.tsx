import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, it } from "vitest";

import { expectHint, profileLoaded, setShowTest } from "../../../test/hiddenHint";
import { renderAt, setupBotTests, signIn } from "../../../test/botKit";
import { server } from "../../../test/server";

setupBotTests();

function emptyLeads() {
  server.use(http.get("*/api/v1/crm/leads", () => HttpResponse.json({ items: [], total: 0 })));
}

describe("Лиды: пустой список и скрытые тестовые компании", () => {
  it.each([
    [false, true],
    [true, false],
  ])("«Показывать тестовые» = %s: подсказка есть = %s", async (showTest, hint) => {
    setShowTest(showTest);
    emptyLeads();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt("/crm/leads?view=all");
    await screen.findByText("Лидов пока нет");
    await expectHint(hint, loaded);
  });

  it("пусто по поиску — подсказки нет", async () => {
    setShowTest(false);
    emptyLeads();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt("/crm/leads?q=zzz");
    await screen.findByText("Ничего не нашли");
    await expectHint(false, loaded);
  });
});
