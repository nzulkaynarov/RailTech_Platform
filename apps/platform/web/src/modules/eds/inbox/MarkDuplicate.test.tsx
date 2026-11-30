import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderAt, setupLetterTests, signIn } from "../../../test/lettersKit";

setupLetterTests();

async function openCard(email: string, number: string) {
  signIn(email);
  renderAt(`/eds/inbox/${number}`);
  expect(await screen.findByRole("heading", { level: 1, name: `Письмо ${number}` })).toBeVisible();
}

describe("EDS · «Похоже на» и «Это дубль ВХ-…» (EDS-DUP, ПОХ-1)", () => {
  it("похожее письмо предложено с причиной; «Дубль» закрывает письмо в один клик", async () => {
    await openCard("registrar@demo.example", "ВХ-99/26");

    const block = await screen.findByRole("heading", { level: 2, name: "Похоже на" });
    const card = block.closest(".pf-sim") as HTMLElement;
    expect(await within(card).findByRole("link", { name: "ВХ-98/26" })).toBeVisible();
    expect(within(card).getByText("Тот же отправитель и тема")).toBeVisible();
    fireEvent.click(within(card).getByRole("button", { name: "Дубль" }));

    expect(await screen.findByText("Дубль письма")).toBeVisible();
    expect(screen.getByRole("link", { name: "ВХ-98/26" })).toBeVisible();
    expect(screen.queryByRole("heading", { level: 2, name: "Похоже на" })).toBeNull();
  });

  it("«Не то» убирает предложение и помнит это", async () => {
    await openCard("registrar@demo.example", "ВХ-99/26");
    const block = await screen.findByRole("heading", { level: 2, name: "Похоже на" });
    const card = block.closest(".pf-sim") as HTMLElement;
    await within(card).findByRole("link", { name: "ВХ-98/26" });
    fireEvent.click(within(card).getByRole("button", { name: "Не то" }));
    expect(within(card).queryByRole("link", { name: "ВХ-98/26" })).toBeNull();
    expect(within(card).getByText("Похожих писем не нашлось.")).toBeVisible();
  });

  it("другое письмо находят поиском, номер не набирают; у письма с резолюцией — подтверждение", async () => {
    await openCard("registrar@demo.example", "ВХ-100/26");

    fireEvent.click(await screen.findByRole("button", { name: "Найти другое письмо" }));
    const dialog = await screen.findByRole("dialog");
    const submit = within(dialog).getByRole("button", { name: "Отметить дублем" });
    expect(submit).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Какое письмо оригинал"), {
      target: { value: "налогам" },
    });
    expect(await within(dialog).findByText("Ничего не нашлось")).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Какое письмо оригинал"), {
      target: { value: "ВХ-108" },
    });
    fireEvent.click(await within(dialog).findByRole("radio", { name: /ВХ-108\/26/ }));
    expect(submit).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Резолюция уже наложена/ }));
    expect(submit).toBeEnabled();
  });

  it("без раздела регистрации блока нет", async () => {
    await openCard("manager@demo.example", "ВХ-108/26");
    expect(screen.queryByRole("heading", { level: 2, name: "Похоже на" })).toBeNull();
  });
});
