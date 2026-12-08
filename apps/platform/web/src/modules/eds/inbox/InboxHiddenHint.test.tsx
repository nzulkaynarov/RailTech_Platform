import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, it } from "vitest";

import { expectHint, profileLoaded, setShowTest } from "../../../test/hiddenHint";
import { renderAt, setupLetterTests, signIn } from "../../../test/lettersKit";
import { server } from "../../../test/server";

setupLetterTests();

function emptyLetters() {
  server.use(http.get("*/eds/letters", () => HttpResponse.json({ items: [], next_cursor: null })));
}

describe("Входящие: пустой список и скрытые тестовые компании", () => {
  it.each([
    [false, true],
    [true, false],
  ])("«Показывать тестовые» = %s: подсказка есть = %s", async (showTest, hint) => {
    setShowTest(showTest);
    emptyLetters();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt("/eds/inbox");
    await screen.findByText("Решений от вас пока не требуется");
    await expectHint(hint, loaded);
  });

  it("«Все» без писем — подсказка есть", async () => {
    setShowTest(false);
    emptyLetters();
    signIn("director@demo.example");
    renderAt("/eds/inbox?status=all");
    await screen.findByText("Входящих писем пока нет");
    await expectHint(true, Promise.resolve());
  });

  it("фильтр по статусу даёт пустоту — подсказки нет", async () => {
    setShowTest(false);
    emptyLetters();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt("/eds/inbox?status=rejected");
    await screen.findByText("Писем с таким статусом нет");
    await expectHint(false, loaded);
  });
});
