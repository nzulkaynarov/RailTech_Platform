import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, it } from "vitest";

import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";
import { expectHint, profileLoaded, setShowTest } from "../../../test/hiddenHint";
import { server } from "../../../test/server";

setupCalcTests();

const RIGHTS = { manage: true, ship: true };

function empty(path: string, body: object) {
  server.use(http.get(`*/api/v1/erp/stock/${path}`, () => HttpResponse.json(body)));
}

describe.each([
  {
    name: "Заказы партнёрам",
    path: "/erp/stock?view=orders",
    filtered: "/erp/stock?view=orders&status=confirmed",
    title: "Заказов партнёрам нет",
    mock: () => {
      empty("orders", { items: [], rights: { ...RIGHTS, prices: true } });
    },
  },
  {
    name: "Приёмка",
    path: "/erp/stock?view=receipts",
    filtered: null,
    title: "Ничего не ждём",
    mock: () => {
      empty("receipts", { pending: [], done: [], rights: RIGHTS });
    },
  },
  {
    name: "Отгрузки",
    path: "/erp/stock?view=shipments",
    filtered: null,
    title: "Отгрузок пока не было",
    mock: () => {
      empty("shipments", { items: [], rights: RIGHTS });
    },
  },
])("Склад · $name: пустой список и скрытые тестовые компании", (list) => {
  it.each([
    [false, true],
    [true, false],
  ])("«Показывать тестовые» = %s: подсказка есть = %s", async (showTest, hint) => {
    setShowTest(showTest);
    list.mock();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt(list.path);
    await screen.findByText(list.title);
    await expectHint(hint, loaded);
  });

  it.runIf(list.filtered !== null)("пусто по фильтру — подсказки нет", async () => {
    setShowTest(false);
    list.mock();
    const loaded = profileLoaded();
    signIn("director@demo.example");
    renderAt(list.filtered ?? list.path);
    await screen.findByText(list.title);
    await expectHint(false, loaded);
  });
});
