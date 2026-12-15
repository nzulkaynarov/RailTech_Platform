import { fireEvent, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";
import { server } from "../../../test/server";

// REQ-CONTACT: контакт заявки на карточке заявки — выбор из людей компании, без ввода текста.
setupCalcTests();

const DRAFT = "ЗВ-2026-120";

async function openDraft(email: string) {
  signIn(email);
  renderAt(`/erp/calc/${encodeURIComponent(DRAFT)}`);
  expect(await screen.findByTestId("request-card-wait")).toBeVisible();
}

describe("Заявка: контакт заявки (REQ-CONTACT)", () => {
  it("ответственный выбирает человека компании; выбор уходит в смену контакта", async () => {
    const sent: unknown[] = [];
    server.use(
      http.post("*/erp/calc/:number/contact", async ({ request }) => {
        sent.push(await request.json());
        return new HttpResponse(null, { status: 500 });
      }),
    );
    await openDraft("universal@demo.example");
    const picker = await screen.findByRole("combobox", { name: "Контакт заявки" });
    fireEvent.mouseDown(picker);
    fireEvent.click(await screen.findByText("Мария Тестова"));
    await waitFor(() => {
      expect(sent).toEqual([{ contact_id: "33" }]);
    });
  });

  it("у компании нет активных людей: вместо выбора — «Добавить человека» в её карточку", async () => {
    server.use(
      http.get("*/people/counterparties/:id/people", () => HttpResponse.json({ items: [] })),
    );
    await openDraft("universal@demo.example");
    const link = await screen.findByRole("link", { name: "Добавить человека" });
    expect(link).toHaveAttribute("href", expect.stringContaining("1003"));
    expect(screen.queryByRole("combobox", { name: "Контакт заявки" })).toBeNull();
  });

  it("без права менять контакт показан только человек, выбора нет", async () => {
    await openDraft("accountant@demo.example");
    expect(await screen.findByText("Алия Демо")).toBeVisible();
    expect(screen.queryByRole("combobox", { name: "Контакт заявки" })).toBeNull();
  });
});
