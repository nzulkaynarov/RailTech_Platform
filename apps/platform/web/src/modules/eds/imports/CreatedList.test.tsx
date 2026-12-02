import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { ImportLink } from "../../../shared/api/generated/model";
import { renderUi } from "../../../test/renderUi";
import { CreatedList, createdPath } from "./CreatedList";
import { CreatedText } from "./CreatedText";

const card = (id: string, label: string): ImportLink => ({
  domain: "erp",
  record_type: "catalog_item",
  record_id: id,
  count: 1,
  label,
});
const price = (id: string, parent: string, label: string): ImportLink => ({
  domain: "erp",
  record_type: "supplier_price",
  record_id: id,
  count: 1,
  label,
  parent_ref: parent,
});
const LINKS: ImportLink[] = [
  card("4821", "Реле промежуточное, S-9"),
  card("4822", "Реле силовое, S-10"),
  price("9054", "4821", "Реле промежуточное, S-9"),
  price("9055", "4822", "Реле силовое, S-10"),
];

describe("«Создано» импорта (ИМП-1б-2)", () => {
  it("в архиве — короткая сводка по видам: «Карточки · 2, цены · 2»", () => {
    renderUi(<CreatedText links={LINKS} />);
    expect(screen.getByText("Карточки · 2, цены · 2")).toBeVisible();
  });

  it("нет ссылок — прочерк, а число складывается со строкой «ещё N» того же вида", () => {
    const { unmount } = renderUi(<CreatedText links={[]} />);
    expect(screen.getByText("—")).toBeInTheDocument();
    unmount();
    renderUi(
      <CreatedText
        links={[
          card("1", "A"),
          { domain: "erp", record_type: "catalog_item", record_id: "rest", count: 249 },
        ]}
      />,
    );
    expect(screen.getByText("Карточки · 250")).toBeVisible();
  });

  it("в боковом окне — название и переход: карточка, цена на своей карточке, строка в расчёте", () => {
    renderUi(
      <CreatedList
        links={[
          ...LINKS.slice(0, 1),
          price("9054", "4821", "Цена S-9"),
          {
            domain: "erp",
            record_type: "request_line",
            record_id: "77",
            count: 1,
            label: "Насос",
            parent_ref: "ЗВ-2026-120",
          },
        ]}
      />,
    );
    const list = screen.getByTestId("import-created-list");
    expect(within(list).getByRole("link", { name: "Реле промежуточное, S-9" })).toHaveAttribute(
      "href",
      "/erp/catalog?item=4821",
    );
    expect(within(list).getByRole("link", { name: "Цена S-9" })).toHaveAttribute(
      "href",
      "/erp/catalog?item=4821",
    );
    expect(within(list).getByRole("link", { name: "Насос" })).toHaveAttribute(
      "href",
      `/erp/calc/${encodeURIComponent("ЗВ-2026-120")}`,
    );
  });

  it("не вошедшее в усечённый список — «и ещё N» без перехода; без названий список не рисуется", () => {
    renderUi(
      <CreatedList
        links={[
          card("1", "Первая"),
          { domain: "erp", record_type: "catalog_item", record_id: "rest", count: 249 },
        ]}
      />,
    );
    expect(screen.getByText(/и ещё 249/)).toBeVisible();
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });

  it("старые ссылки без названия показываются только сводкой", () => {
    renderUi(
      <CreatedList links={[{ domain: "erp", record_type: "request", record_id: "7", count: 9 }]} />,
    );
    expect(screen.getByText("Заявка · 9")).toBeVisible();
    expect(screen.queryByTestId("import-created-list")).toBeNull();
  });

  it("адрес строится по виду и ссылке; цена без карточки и неизвестный вид — без адреса", () => {
    expect(createdPath(card("5", "x"))).toBe("/erp/catalog?item=5");
    expect(createdPath({ ...price("1", "9", "x"), parent_ref: null })).toBeNull();
    expect(createdPath({ ...card("1", "x"), record_type: "lead", domain: "crm" })).toBeNull();
  });
});
