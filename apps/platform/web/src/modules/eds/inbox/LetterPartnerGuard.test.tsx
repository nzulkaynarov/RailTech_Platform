import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { readLetters, writeLetters } from "../../../mocks/fixtures/letters";
import { renderAt, setupLetterTests, signIn } from "../../../test/lettersKit";
import { server } from "../../../test/server";

setupLetterTests();

// PARTNER-GUARD, путь «письмо → Заявка клиента»: заявки с лидом тут нет, компания может быть заведена по названию из письма —
// предупреждение держится на почте человека (отправитель письма или то, что ввёл сотрудник).
const WARNING = "У компании открыта заявка на подключение партнёром";
const CANDIDATE = "partner.letter@candidate.example";

function senderContact(contact: string | null): void {
  writeLetters(
    readLetters().map((l) =>
      l.number === "ВХ-108/26" ? { ...l, sender: { ...l.sender, contact } } : l,
    ),
  );
}

async function openForm(): Promise<HTMLElement> {
  signIn("manager@demo.example");
  renderAt("/eds/inbox/ВХ-108/26");
  fireEvent.click(await screen.findByRole("button", { name: "Заявка клиента" }));
  return screen.findByRole("dialog", { name: /ВХ-108\/26: заявка клиента/ });
}

function open(sheet: HTMLElement, title: string): void {
  const head = within(sheet).queryByRole("button", {
    name: new RegExp(`^${title}`),
    expanded: false,
  });
  if (head) fireEvent.click(head);
}

describe("PARTNER-GUARD: заявка клиента из письма", () => {
  it("почта отправителя письма у открытой заявки партнёра: предупреждение, приглашение выключено", async () => {
    senderContact(CANDIDATE);
    const sheet = await openForm();

    expect(await within(sheet).findByText(WARNING)).toBeVisible();
    open(sheet, "Проверка");
    const invite = await within(sheet).findByRole("switch", { name: "Пригласить в кабинет" });
    expect(invite).not.toBeChecked();
    expect(within(sheet).getByText(/Приглашения в кабинет не будет\./)).toBeVisible();
  });

  it("письмо без почты: предупреждения нет, клиенту ничего не уходит", async () => {
    senderContact(null);
    const sheet = await openForm();
    expect(within(sheet).queryByText(WARNING)).toBeNull();
    open(sheet, "Проверка");
    expect(await within(sheet).findByText(/Клиенту ничего не уйдёт/)).toBeVisible();
  });

  it("сервер спрашивают по почте письма", async () => {
    let asked: URLSearchParams | null = null;
    server.use(
      http.get("*/people/partner-hint", ({ request }) => {
        asked = new URL(request.url).searchParams;
        return HttpResponse.json({ partner_hint: null });
      }),
    );
    senderContact(CANDIDATE);
    await openForm();

    await waitFor(() => {
      expect(asked?.get("email")).toBe(CANDIDATE);
    });
  });

  it("чужая почта: предупреждения нет, приглашение включено", async () => {
    senderContact("someone@else.example");
    const sheet = await openForm();
    expect(within(sheet).queryByText(WARNING)).toBeNull();
    open(sheet, "Проверка");
    expect(
      await within(sheet).findByRole("switch", { name: "Пригласить в кабинет" }),
    ).toBeChecked();
  });

  it("почту сотрудник ввёл сам: предупреждение появляется и у неё", async () => {
    senderContact(null);
    const sheet = await openForm();
    open(sheet, "Контакт");
    fireEvent.change(await within(sheet).findByLabelText("Почта"), {
      target: { value: CANDIDATE },
    });

    // шаг «Клиент» свёрнут — итог виден на проверке: приглашение выключено само
    open(sheet, "Проверка");
    const invite = await within(sheet).findByRole("switch", { name: "Пригласить в кабинет" });
    await waitFor(() => {
      expect(invite).not.toBeChecked();
    });
  });
});
