import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { patchProfile } from "../../../mocks/profileStore";
import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";
import { server } from "../../../test/server";

setupCalcTests();

describe("Заявки: пустой список и скрытые тестовые компании", () => {
  it.each([
    [false, true],
    [true, false],
  ])("«Показывать тестовые» = %s: подсказка есть = %s", async (showTest, hint) => {
    patchProfile("u-demo-director", { showTest });
    server.use(
      http.get("*/api/v1/erp/calc/requests", () =>
        HttpResponse.json({ items: [], total: 0, offset: 0, limit: 25 }),
      ),
    );
    signIn("director@demo.example");
    renderAt("/erp/requests");
    expect(await screen.findByText("Открытых заявок нет")).toBeVisible();
    expect(screen.queryByText("Заданий на расчёт нет")).toBeNull();
    if (hint) {
      expect(
        await screen.findByText(/Тестовые компании скрыты, их включают в профиле\./),
      ).toBeVisible();
    } else {
      await screen.findByText(/Пока пусто\./);
      expect(screen.queryByText(/Тестовые компании скрыты/)).toBeNull();
    }
  });
});
