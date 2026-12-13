import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { resetImports } from "../../../mocks/edsImports";
import { renderAt, setupCatalogTests, signIn } from "../../../test/catalogKit";
import { server } from "../../../test/server";

setupCatalogTests();

// Загрузка прайса каталога — общее окно «Импорт» с типом «прайс каталога» (ADR-0034, ИМП-6): закупщик без возможности
// «Импорт» регистрирует прайс по праву снабжения и получает номер IMP.

const xlsx = () =>
  new File(["PK\u0003\u0004 price"], "werk-nordlicht.xlsx", {
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  });

describe("Каталог → «Загрузить прайс» открывает общее окно «Импорт»", () => {
  it("закупщик: окно с шаблоном, файл уходит с типом «прайс каталога», в ответ — номер импорта", async () => {
    resetImports();
    const asked: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST" && request.url.includes("/eds/imports"))
        asked.push(request.url);
    });
    signIn("supply@demo.example");
    renderAt("/erp/catalog");
    const open = await screen.findByRole("link", { name: "Загрузить прайс" });
    expect(open.getAttribute("href")).toBe("/erp/catalog?import=price");
    fireEvent.click(open);
    const dialog = await screen.findByRole("dialog", { name: "Импорт" });
    expect(within(dialog).getByRole("button", { name: "Скачать шаблон xlsx" })).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Выбрать файл"), {
      target: { files: [xlsx()] },
    });
    expect(await within(dialog).findByText(/Импорт IMP-\d+-\d+/)).toBeInTheDocument();
    expect(asked.some((url) => new URL(url).searchParams.get("type") === "price_list")).toBe(true);
    // закрытие окна возвращает на каталог без параметра
    fireEvent.keyDown(dialog, { key: "Escape", keyCode: 27 });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Импорт" })).toBeNull();
    });
  });

  it("отказ в типе не теряется: сообщение в окне, номера нет", async () => {
    resetImports();
    server.use(
      http.post("*/eds/imports", () =>
        HttpResponse.json(
          { code: "FORBIDDEN", message: "Этот тип документа вам регистрировать нельзя." },
          { status: 403 },
        ),
      ),
    );
    signIn("supply@demo.example");
    renderAt("/erp/catalog?import=price");
    const dialog = await screen.findByRole("dialog", { name: "Импорт" });
    fireEvent.change(within(dialog).getByLabelText("Выбрать файл"), {
      target: { files: [xlsx()] },
    });
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    expect(within(dialog).queryByText(/Импорт IMP-/)).toBeNull();
  });
});

describe("Прежняя вкладка «Загрузка прайса» удалена (IMPORT-PRICE-2)", () => {
  it("старый адрес `?part=import` открывает общее окно «Импорт», вкладки и её заголовка нет", async () => {
    resetImports();
    signIn("supply@demo.example");
    renderAt("/erp/catalog?part=import");
    const dialog = await screen.findByRole("dialog", { name: "Импорт" });
    expect(within(dialog).getByRole("button", { name: "Скачать шаблон xlsx" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Загрузка прайса" })).toBeNull();
    expect(screen.queryByLabelText("Файл прайса")).toBeNull();
    expect(screen.getByRole("heading", { level: 1, name: "Товары" })).toBeInTheDocument();
  });

  it("без права на каталог старый адрес показывает «Загрузка прайса недоступна», а не каталог без окна", async () => {
    resetImports();
    signIn("manager@demo.example");
    renderAt("/erp/catalog?part=import");
    expect(await screen.findByText("Загрузка прайса недоступна")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Импорт" })).toBeNull();
  });
});
