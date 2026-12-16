import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { readErpCatalog } from "../../../mocks/fixtures/erpCatalog";
import { chooseOption } from "../../../test/fields";
import { server } from "../../../test/server";
import { findModal, renderAt, setupCatalogTests, signIn } from "../../../test/catalogKit";

setupCatalogTests();

const statusOf = (id: string) => readErpCatalog().items.find((i) => i.id === id)?.status;

/** Карточка позиции: id 1 используется в КП и на складе, id 5 («Пусконаладочные работы») нигде. */
async function openCard(email: string, id: string, name: string | RegExp) {
  signIn(email);
  renderAt(`/erp/catalog?item=${id}`);
  return screen.findByRole("dialog", { name });
}

describe("Карточка: в архив, вернуть, удалить", () => {
  it("«В архив» без вопроса, карточка помечена, «Вернуть из архива» возвращает черновик", async () => {
    const card = await openCard("supply@demo.example", "5", "Пусконаладочные работы");
    fireEvent.click(await within(card).findByRole("button", { name: "В архив" }));

    expect(await within(card).findByRole("button", { name: "Вернуть из архива" })).toBeVisible();
    expect(within(card).getByText(/Карточка в архиве/)).toBeVisible();
    expect(statusOf("5")).toBe("ARCHIVED");
    expect(screen.queryByRole("dialog", { name: /Удалить карточку/ })).toBeNull();
    // архивной карточке не предлагают правку и публикацию
    expect(within(card).queryByRole("button", { name: "Редактировать" })).toBeNull();
    expect(await screen.findByText(/В архиве: 1/)).toBeInTheDocument();

    fireEvent.click(within(card).getByRole("button", { name: "Вернуть из архива" }));
    expect(await within(card).findByRole("button", { name: "В архив" })).toBeVisible();
    expect(statusOf("5")).toBe("DRAFT");
  });

  it("«Вернуть» в тосте отменяет архив", async () => {
    const card = await openCard("supply@demo.example", "5", "Пусконаладочные работы");
    fireEvent.click(await within(card).findByRole("button", { name: "В архив" }));
    const undo = await screen.findByRole("button", { name: "Вернуть" });
    fireEvent.click(undo);
    await waitFor(() => {
      expect(statusOf("5")).toBe("DRAFT");
    });
  });

  it("«Удалить» — с подтверждением, которое говорит, что произойдёт; карточка исчезает", async () => {
    const card = await openCard("supply@demo.example", "5", "Пусконаладочные работы");
    fireEvent.click(await within(card).findByRole("button", { name: "Удалить" }));

    const confirm = await findModal(/Удалить карточку «Пусконаладочные работы»\?/);
    expect(within(confirm).getByText(/вернуть их будет нельзя/)).toBeInTheDocument();
    expect(readErpCatalog().items.some((i) => i.id === "5")).toBe(true);
    fireEvent.click(within(confirm).getByRole("button", { name: "Удалить" }));

    await waitFor(() => {
      expect(readErpCatalog().items.some((i) => i.id === "5")).toBe(false);
    });
  });

  it("карточка в документах: «Удалить» нет, названо где используется, «В архив» остаётся", async () => {
    const card = await openCard("supply@demo.example", "1", "Кабель силовой ВВГнг 3×2,5");
    expect(
      await within(card).findByText(/Карточку нельзя удалить: она используется/),
    ).toBeVisible();
    expect(within(card).getByText(/КП: КП-2026-0071, КП-2026-0072/)).toBeVisible();
    expect(within(card).getByText(/Склад: 3 зап\./)).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Удалить" })).toBeNull();
    expect(within(card).getByRole("button", { name: "В архив" })).toBeEnabled();
  });

  it("карточку успели использовать: отказ ERP называет где и оставляет «В архив»", async () => {
    server.use(
      http.delete("*/erp/catalog/items/5", () =>
        HttpResponse.json(
          {
            code: "CONFLICT",
            message: "x",
            source: "erp",
            details: {
              reason: "product_in_documents",
              used_in: [{ kind: "invoice", count: 1, refs: [{ id: "9", number: "INV-0009" }] }],
            },
          },
          { status: 409 },
        ),
      ),
    );
    const card = await openCard("supply@demo.example", "5", "Пусконаладочные работы");
    fireEvent.click(await within(card).findByRole("button", { name: "Удалить" }));
    const confirm = await findModal(/Удалить карточку/);
    fireEvent.click(within(confirm).getByRole("button", { name: "Удалить" }));

    expect(await within(card).findByText(/Счёт: INV-0009/)).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Удалить" })).toBeNull();
    expect(within(card).getByRole("button", { name: "В архив" })).toBeVisible();
    expect(readErpCatalog().items.some((i) => i.id === "5")).toBe(true);
  });

  it("двойной щелчок по «В архив» отправляет один запрос", async () => {
    let calls = 0;
    server.use(
      http.post("*/erp/catalog/items/5/archive", async () => {
        calls += 1;
        await new Promise((resolve) => setTimeout(resolve, 80));
        return HttpResponse.json({}, { status: 500 });
      }),
    );
    const card = await openCard("supply@demo.example", "5", "Пусконаладочные работы");
    const button = await within(card).findByRole("button", { name: "В архив" });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => {
      expect(calls).toBe(1);
    });
  });

  it("без права на изменение кнопок архива нет", async () => {
    const card = await openCard("manager@demo.example", "5", "Пусконаладочные работы");
    await within(card).findByText(/Пусконаладочные работы/);
    expect(within(card).queryByRole("button", { name: "В архив" })).toBeNull();
    expect(within(card).queryByRole("button", { name: "Удалить" })).toBeNull();
  });
});

describe("Список позиций: пакетный архив", () => {
  it("выбрать строки → «Выбрано: 2» → «В архив» без вопроса; в виде «В архиве» — «Вернуть из архива»", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/catalog");
    await screen.findByRole("button", { name: /Открыть позицию Кабель силовой/ });

    fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать: Пусконаладочные работы" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать: Монтаж насосного агрегата" }));
    const bar = await screen.findByRole("region", { name: "Выбранные позиции" });
    expect(within(bar).getByText(/Выбрано: 2/)).toBeVisible();

    fireEvent.click(within(bar).getByRole("button", { name: "В архив" }));
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Выбранные позиции" })).toBeNull();
    });
    expect(statusOf("5")).toBe("ARCHIVED");
    expect(await screen.findByText(/В архиве: 2/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Открыть позицию Пусконаладочные/ })).toBeNull();

    await chooseOption(screen.getByRole("combobox", { name: "Вид списка" }), "В архиве");
    const archived = await screen.findByRole("button", {
      name: /Открыть позицию Пусконаладочные/,
    });
    expect(archived).toBeVisible();
    fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать: Пусконаладочные работы" }));
    const back = await screen.findByRole("region", { name: "Выбранные позиции" });
    fireEvent.click(within(back).getByRole("button", { name: "Вернуть из архива" }));
    await waitFor(() => {
      expect(statusOf("5")).toBe("DRAFT");
    });
  });

  it("двойной щелчок по «В архив» в панели отправляет один запрос", async () => {
    let calls = 0;
    server.use(
      http.post("*/erp/catalog/items/bulk-archive", async () => {
        calls += 1;
        await new Promise((resolve) => setTimeout(resolve, 80));
        return HttpResponse.json({ done: ["5"], skipped: [] });
      }),
    );
    signIn("supply@demo.example");
    renderAt("/erp/catalog");
    await screen.findByRole("button", { name: /Открыть позицию Кабель силовой/ });
    fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать: Пусконаладочные работы" }));
    const bar = await screen.findByRole("region", { name: "Выбранные позиции" });
    const button = within(bar).getByRole("button", { name: "В архив" });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => {
      expect(calls).toBe(1);
    });
  });

  it("без права на изменение флажков выбора нет", async () => {
    signIn("manager@demo.example");
    renderAt("/erp/catalog");
    await screen.findByRole("button", { name: /Открыть позицию Кабель силовой/ });
    expect(screen.queryByRole("checkbox", { name: /Выбрать:/ })).toBeNull();
  });
});
