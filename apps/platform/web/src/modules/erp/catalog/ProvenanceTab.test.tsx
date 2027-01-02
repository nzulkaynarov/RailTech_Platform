import { fireEvent, screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../../test/server";
import { renderAt, setupCatalogTests, signIn } from "../../../test/catalogKit";
import { valueText } from "./provenanceValue";

setupCatalogTests();

describe("Карточка товара: «Происхождение и история» (ИМП-2Б)", () => {
  it("вкладка показывает начало, у каждого значения — откуда, кто утвердил и ссылку на импорт", async () => {
    signIn("supply@demo.example");
    renderAt("/erp/catalog?item=1");
    const drawer = await screen.findByRole("dialog", { name: "Кабель силовой ВВГнг 3×2,5" });
    fireEvent.click(within(drawer).getByRole("tab", { name: "Происхождение и история" }));
    expect(await within(drawer).findByText("Значения и их происхождение")).toBeVisible();
    const row = within(drawer).getByRole("row", { name: /Артикул\s*ВВГ-3-2\.5/ });
    // ссылка на начало ведёт в окно проверки этого импорта (только просмотр)
    expect(within(row).getByRole("link", { name: /^Импорт/ })).toHaveAttribute(
      "href",
      expect.stringMatching(/^\/eds\/imports\?review=/),
    );
    expect(within(row).getByText("из документа")).toBeVisible();
    // «заведено до учёта происхождения» названо словами, а не пустой ячейкой
    expect(within(drawer).getByText("Заведено до учёта происхождения")).toBeVisible();
    expect(within(drawer).getByText("предложено и принято")).toBeVisible();
    // человек известен — в колонках «Кто утвердил» и «Кто» его имя, а не слово «Сотрудник»
    expect(within(row).getByText("Анна Каримова")).toBeVisible();
    expect(within(drawer).queryByText("Сотрудник")).toBeNull();
  });

  it("раздел «Импорт» закрыт — начало названо без ссылки в отказ (GATES-KNOWN-1)", async () => {
    window.localStorage.setItem(
      "rt-pf-mock-limits",
      JSON.stringify({ readerResources: { "dashboard.queue": "full", "erp.stock": "read" } }),
    );
    signIn("supply@demo.example");
    renderAt("/erp/catalog?item=1");
    const drawer = await screen.findByRole("dialog", { name: "Кабель силовой ВВГнг 3×2,5" });
    fireEvent.click(within(drawer).getByRole("tab", { name: "Происхождение и история" }));
    const row = await within(drawer).findByRole("row", { name: /Артикул\s*ВВГ-3-2\.5/ });
    expect(within(row).getByText(/^Импорт/)).toBeVisible();
    expect(within(row).queryByRole("link", { name: /^Импорт/ })).toBeNull();
  });

  it("нет доступа к происхождению — слова вместо пустой вкладки", async () => {
    server.use(
      http.get("*/erp/catalog/items/:id/provenance", () =>
        HttpResponse.json({ code: "FORBIDDEN", message: "x", source: "bff" }, { status: 403 }),
      ),
    );
    signIn("supply@demo.example");
    renderAt("/erp/catalog?item=1");
    const drawer = await screen.findByRole("dialog", { name: "Кабель силовой ВВГнг 3×2,5" });
    fireEvent.click(within(drawer).getByRole("tab", { name: "Происхождение и история" }));
    expect(await within(drawer).findByText("Раздел вам не открыт")).toBeVisible();
  });

  it("значение поля — строка как есть, пустое — «—», объект — коротким JSON", () => {
    expect(valueText("GV-100-16")).toBe("GV-100-16");
    expect(valueText(null)).toBe("—");
    expect(valueText({ a: 1 })).toBe('{"a":1}');
  });
});
