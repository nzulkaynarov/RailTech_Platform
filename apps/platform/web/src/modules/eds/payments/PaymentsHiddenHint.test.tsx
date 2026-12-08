import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { expectHint, profileLoaded, setShowTest } from "../../../test/hiddenHint";
import { renderAt, setupPaymentTests, signIn } from "../../../test/paymentsKit";
import { server } from "../../../test/server";

setupPaymentTests();

function emptyBoard() {
  server.use(
    http.get("*/eds/payments", ({ request }) =>
      HttpResponse.json({
        tab: new URL(request.url).searchParams.get("tab") ?? "awaiting",
        count: 0,
        counts: { to_issue: 0, awaiting: 0, proofs: 0, overdue: 0 },
        memos_to_pay: 0,
        bank_details_ready: true,
        items: [],
        sources: { erp: "ok", eds: "ok" },
      }),
    ),
  );
}

describe("Счета и оплаты: пустой список и скрытые тестовые компании", () => {
  it.each([
    [false, true],
    [true, false],
  ])("«Показывать тестовые» = %s: подсказка есть = %s", async (showTest, hint) => {
    setShowTest(showTest);
    emptyBoard();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt("/eds/payments");
    expect(await screen.findByText("Нет счетов, которые ждут оплаты")).toBeVisible();
    await expectHint(hint, loaded);
  });

  it("пустой поиск — подсказки нет", async () => {
    setShowTest(false);
    emptyBoard();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt("/eds/payments?q=zzz");
    expect(await screen.findByText("Ничего не найдено")).toBeVisible();
    await expectHint(false, loaded);
  });
});
