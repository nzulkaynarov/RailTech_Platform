import { fireEvent, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { chooseOption } from "../../../test/fields";
import { renderUi } from "../../../test/renderUi";
import { server } from "../../../test/server";
import { UnlistedPositions } from "./UnlistedPositions";

const QUEUE = {
  items: [
    { text: "Старший кладовщик", count: 3, suggested_code: "starshiy_kladovshchik" },
    { text: "Водитель", count: 1, suggested_code: "voditel" },
  ],
};

function mock(sent: { url: string; body: unknown }[], skipped = 0) {
  server.use(
    http.get("*/admin/staff-positions/unlisted", () => HttpResponse.json(QUEUE)),
    http.get("*/dictionaries/staff-positions", () =>
      HttpResponse.json({
        items: [
          {
            code: "sales_manager",
            name: { ru: "Менеджер по продажам", uz: "", en: "" },
            attrs: {},
            active: true,
            position: 1,
            used: null,
            source: null,
          },
        ],
      }),
    ),
    http.post("*/admin/staff-positions/unlisted/:action", async ({ request }) => {
      sent.push({ url: new URL(request.url).pathname, body: await request.json() });
      return HttpResponse.json({ bound: 3, skipped });
    }),
  );
}

describe("Очередь «Не из справочника»", () => {
  it("строки: текст, число сотрудников, предложенный код", async () => {
    mock([]);
    renderUi(<UnlistedPositions readOnly={false} />);
    expect(await screen.findByText("Старший кладовщик")).toBeVisible();
    expect(screen.getByText("3")).toBeVisible();
    expect(screen.getByLabelText("Код: Старший кладовщик")).toHaveValue("starshiy_kladovshchik");
  });

  it("«Добавить в справочник» шлёт текст и поправленный код; пропущенные названы числом", async () => {
    const sent: { url: string; body: unknown }[] = [];
    mock(sent, 2);
    renderUi(<UnlistedPositions readOnly={false} />);
    const code = await screen.findByLabelText("Код: Старший кладовщик");
    fireEvent.change(code, { target: { value: "storekeeper_senior" } });
    fireEvent.click(
      screen.getAllByRole("button", { name: "Добавить в справочник" }).at(0) as HTMLElement,
    );
    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]?.url).toMatch(/unlisted\/add$/);
    expect(sent[0]?.body).toEqual({ text: "Старший кладовщик", code: "storekeeper_senior" });
    expect(await screen.findByText(/Не привязано: 2/)).toBeVisible();
  });

  it("«Это…» привязывает к существующей без создания", async () => {
    const sent: { url: string; body: unknown }[] = [];
    mock(sent);
    renderUi(<UnlistedPositions readOnly={false} />);
    await screen.findByText("Старший кладовщик");
    await chooseOption(
      screen.getByRole("combobox", {
        name: "Привязать к существующей должности: Старший кладовщик",
      }),
      "Менеджер по продажам",
    );
    await waitFor(() => {
      expect(sent[0]?.url).toMatch(/unlisted\/link$/);
    });
    expect(sent[0]?.body).toEqual({ text: "Старший кладовщик", code: "sales_manager" });
  });

  it("текст совпадает с названием должности (регистр, пробелы, ё/е): вместо создания — «Это: <должность>»", async () => {
    const sent: { url: string; body: unknown }[] = [];
    mock(sent);
    server.use(
      http.get("*/admin/staff-positions/unlisted", () =>
        HttpResponse.json({
          items: [{ text: "  менеджер  по ПРОДАЖАМ ", count: 2, suggested_code: "menedzher" }],
        }),
      ),
    );
    renderUi(<UnlistedPositions readOnly={false} />);
    const link = await screen.findByRole("button", { name: "Это: Менеджер по продажам" });
    expect(screen.queryByRole("button", { name: "Добавить в справочник" })).toBeNull();
    fireEvent.click(link);
    await waitFor(() => {
      expect(sent[0]?.url).toMatch(/unlisted\/link$/);
    });
    expect(sent[0]?.body).toEqual({ text: "  менеджер  по ПРОДАЖАМ ", code: "sales_manager" });
  });

  it("сервер ответил name_taken (справочник пополнили в другом окне): понятный текст", async () => {
    mock([]);
    server.use(
      http.post("*/admin/staff-positions/unlisted/add", () =>
        HttpResponse.json(
          { code: "CONFLICT", message: "x", source: "erp", details: { reason: "name_taken" } },
          { status: 409 },
        ),
      ),
    );
    renderUi(<UnlistedPositions readOnly={false} />);
    await screen.findByText("Водитель");
    fireEvent.click(
      screen.getAllByRole("button", { name: "Добавить в справочник" }).at(0) as HTMLElement,
    );
    expect(await screen.findByText(/Такая должность уже есть/)).toBeVisible();
  });

  it("очередь пуста: слова вместо таблицы", async () => {
    server.use(
      http.get("*/admin/staff-positions/unlisted", () => HttpResponse.json({ items: [] })),
    );
    renderUi(<UnlistedPositions readOnly={false} />);
    expect(await screen.findByText("Все должности сотрудников — из справочника.")).toBeVisible();
  });
});
