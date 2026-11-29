import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { chooseOption } from "../../../test/fields";
import {
  findPartnerCard,
  partnerPath,
  renderAt,
  setupCatalogTests,
  signIn,
} from "../../../test/catalogKit";
import { server } from "../../../test/server";

setupCatalogTests();

async function openCard(email: string): Promise<HTMLElement> {
  signIn(email);
  renderAt(partnerPath("2"));
  const card = await findPartnerCard("АО «Южный Металл»");
  await within(card).findByRole("table");
  return card;
}

describe("Партнёр · «Подтвердить актуальность» за партнёра (ПАРТНЁР-ЗА-1)", () => {
  it("выбранные цены: без «как» и «от кого» не уходит, потом уходит с выбранными номерами", async () => {
    const sent: unknown[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.url.endsWith("/offers/confirm")) sent.push(await request.clone().json());
    });
    const card = await openCard("supply@demo.example");
    expect(within(card).getByRole("button", { name: "Подтвердить актуальность" })).toBeVisible();

    fireEvent.click(within(card).getAllByRole("checkbox", { name: /^Выбрать:/ })[0] as HTMLElement);
    fireEvent.click(within(card).getByRole("button", { name: "Подтвердить выбранные (1)" }));
    const dialog = await screen.findByRole("dialog", { name: "Подтвердить актуальность цен" });
    expect(within(dialog).getByText("Выбрано цен: 1")).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить" }));
    expect(await within(dialog).findByText("Укажите, как пришло")).toBeInTheDocument();
    expect(sent).toHaveLength(0);

    await chooseOption(within(dialog).getByRole("combobox", { name: "Как пришло" }), "Звонок");
    fireEvent.change(within(dialog).getByRole("textbox", { name: "От кого" }), {
      target: { value: "Иванов И." },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить" }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Подтвердить актуальность цен" })).toBeNull();
    });
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({ channel: "phone", from_name: "Иванов И.", offer_ids: ["2"] });
  });

  it("без отметок подтверждаются все цены; пропущенные по сроку названы", async () => {
    server.use(
      http.post("*/erp/catalog/suppliers/:id/offers/confirm", () =>
        HttpResponse.json({ confirmed: 1, expired: 1 }),
      ),
    );
    const card = await openCard("supply@demo.example");
    fireEvent.click(within(card).getByRole("button", { name: "Подтвердить актуальность" }));
    const dialog = await screen.findByRole("dialog", { name: "Подтвердить актуальность цен" });
    expect(within(dialog).getByText("Все цены партнёра")).toBeInTheDocument();
    await chooseOption(within(dialog).getByRole("combobox", { name: "Как пришло" }), "Письмо");
    fireEvent.change(within(dialog).getByRole("textbox", { name: "От кого" }), {
      target: { value: "Отдел продаж" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить" }));
    expect(await screen.findByText("Подтверждено цен: 1, срок истёк у 1")).toBeVisible();
  });

  it("без поля «цены поставщиков» кнопки нет: цены скрыты", async () => {
    const card = await openCard("engineer@demo.example");
    expect(within(card).queryByRole("button", { name: /Подтвердить актуальность/ })).toBeNull();
  });
});
