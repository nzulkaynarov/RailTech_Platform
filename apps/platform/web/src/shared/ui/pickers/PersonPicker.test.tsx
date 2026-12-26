import { fireEvent, screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { renderUi } from "../../../test/renderUi";
import { server } from "../../../test/server";
import { PersonPicker } from "./PersonPicker";

const people = (names: string[]) =>
  http.get("*/counterparties/:id/people", () =>
    HttpResponse.json({ items: names.map((name, index) => ({ id: String(index + 1), name })) }),
  );

async function search(names: string[]) {
  server.use(people(names));
  renderUi(<PersonPicker id="person" companyId="7" value="" onChange={() => undefined} />);
  const input = screen.getByRole("combobox");
  fireEvent.mouseDown(input);
  fireEvent.change(input, { target: { value: "яяя" } });
}

describe("поиск человека контрагента", () => {
  it("люди есть, но никто не подошёл — не «в карточке нет людей»", async () => {
    await search(["Анна Демова"]);
    expect(await screen.findByText("Никого не нашлось по этому запросу")).toBeInTheDocument();
    expect(screen.queryByText("В карточке компании нет людей")).toBeNull();
  });

  it("людей нет — так и сказано", async () => {
    await search([]);
    expect(await screen.findByText("В карточке компании нет людей")).toBeInTheDocument();
  });
});
