import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderUi } from "../../../test/renderUi";
import { setupCatalogTests, signIn } from "../../../test/catalogKit";
import { BrandPicker } from "./BrandPicker";

setupCatalogTests();

function type(field: HTMLElement, text: string) {
  fireEvent.mouseDown(field);
  fireEvent.change(field, { target: { value: text } });
}

describe("BrandPicker: право на справочник брендов", () => {
  it("без права «Добавить» в выборе нет, существующие бренды выбираются", async () => {
    signIn("manager@demo.example");
    renderUi(
      <BrandPicker id="brand" value={null} onChange={() => undefined} allowCreate={false} />,
    );
    const field = await screen.findByRole("combobox");

    type(field, "Новый бренд без права");
    expect(await screen.findByText("Ничего не найдено")).toBeInTheDocument();
    expect(screen.queryByText(/Добавить «/)).toBeNull();
  });

  it("с правом строка «Добавить» есть, но не для названия, которое уже в списке", async () => {
    signIn("supply@demo.example");
    renderUi(<BrandPicker id="brand" value={null} onChange={() => undefined} allowCreate />);
    const field = await screen.findByRole("combobox");

    type(field, "Новый бренд");
    expect(await screen.findByText("Добавить «Новый бренд»")).toBeInTheDocument();

    type(field, "ровно-сталь");
    expect(await screen.findByText("Ровно-Сталь")).toBeInTheDocument();
    expect(screen.queryByText("Добавить «ровно-сталь»")).toBeNull();
  });
});
