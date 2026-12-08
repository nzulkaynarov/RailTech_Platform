import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, it } from "vitest";

import { renderAt, setupEdsTests, signIn } from "../../../test/edsKit";
import { expectHint, profileLoaded, setShowTest } from "../../../test/hiddenHint";
import { server } from "../../../test/server";

setupEdsTests();

function emptyDocuments() {
  server.use(
    http.get("*/eds/documents", () => HttpResponse.json({ items: [], next_cursor: null })),
  );
}

describe("Все документы: пустой реестр и скрытые тестовые компании", () => {
  it.each([
    [false, true],
    [true, false],
  ])("«Показывать тестовые» = %s: подсказка есть = %s", async (showTest, hint) => {
    setShowTest(showTest);
    emptyDocuments();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt("/eds/documents");
    await screen.findByText("В реестре пока пусто");
    await expectHint(hint, loaded);
  });

  it("пусто по типу или статусу — подсказки нет", async () => {
    setShowTest(false);
    emptyDocuments();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt("/eds/documents?kind=contract");
    await screen.findByText("По этим условиям ничего нет");
    await expectHint(false, loaded);
  });
});
