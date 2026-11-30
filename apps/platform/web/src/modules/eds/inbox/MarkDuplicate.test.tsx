import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../../test/server";
import { renderAt, setupLetterTests, signIn } from "../../../test/lettersKit";

setupLetterTests();

async function openCard(email: string, number: string) {
  signIn(email);
  renderAt(`/eds/inbox/${number}`);
  expect(await screen.findByRole("heading", { level: 1, name: `Письмо ${number}` })).toBeVisible();
}

describe("EDS · «Похоже на» и «Это дубль ВХ-…» (EDS-DUP, ПОХ-1)", () => {
  it("похожее письмо предложено с причиной; «Это дубль ВХ-98/26» закрывает письмо в один клик", async () => {
    await openCard("registrar@demo.example", "ВХ-99/26");

    const block = await screen.findByRole("heading", { level: 2, name: "Похоже на" });
    const card = block.closest(".pf-sim") as HTMLElement;
    expect(await within(card).findByRole("link", { name: "ВХ-98/26" })).toBeVisible();
    expect(within(card).getByText("Тот же отправитель и тема")).toBeVisible();
    fireEvent.click(within(card).getByRole("button", { name: "Это дубль ВХ-98/26" }));

    expect(await screen.findByText("Дубль письма")).toBeVisible();
    expect(screen.getByRole("link", { name: "ВХ-98/26" })).toBeVisible();
    expect(screen.queryByRole("heading", { level: 2, name: "Похоже на" })).toBeNull();
  });

  it("у оригинала более позднее письмо только показано: закрыть его одним нажатием нельзя", async () => {
    await openCard("registrar@demo.example", "ВХ-98/26");

    const block = await screen.findByRole("heading", { level: 2, name: "Похоже на" });
    const card = block.closest(".pf-sim") as HTMLElement;
    expect(await within(card).findByRole("link", { name: "ВХ-99/26" })).toBeVisible();
    expect(within(card).queryByRole("button")).toBeNull();
    // Закрыть ВХ-98 дублем ВХ-99 по-прежнему можно — осознанно, через окно «Это дубль».
    expect(screen.getByRole("button", { name: "Это дубль" })).toBeVisible();
  });

  it("нет похожих — блока нет; ошибка загрузки — ошибка, а не «ничего не нашлось»", async () => {
    await openCard("registrar@demo.example", "ВХ-108/26");
    expect(screen.getByRole("button", { name: "Это дубль" })).toBeVisible();
    expect(screen.queryByRole("heading", { level: 2, name: "Похоже на" })).toBeNull();
    expect(screen.queryByText(/не нашлось/)).toBeNull();

    cleanup();
    server.use(
      http.get("*/eds/letters/:id/similar", () =>
        HttpResponse.json({ code: "INTERNAL", message: "boom" }, { status: 500 }),
      ),
    );
    await openCard("registrar@demo.example", "ВХ-99/26");
    expect(await screen.findByText("Не удалось загрузить похожие письма")).toBeInTheDocument();
    expect(screen.queryByText(/не нашлось/)).toBeNull();
  });

  it("ошибка поиска в окне — ошибка, а не «Ничего не нашлось»", async () => {
    server.use(
      http.get("*/eds/letters", () =>
        HttpResponse.json({ code: "INTERNAL", message: "boom" }, { status: 500 }),
      ),
    );
    await openCard("registrar@demo.example", "ВХ-100/26");
    fireEvent.click(await screen.findByRole("button", { name: "Это дубль" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Какое письмо оригинал"), {
      target: { value: "налогам" },
    });
    expect(await within(dialog).findByText("Не удалось выполнить поиск")).toBeInTheDocument();
    expect(within(dialog).queryByText("Ничего не нашлось")).toBeNull();
  });

  it("другое письмо находят поиском, номер не набирают; у письма с резолюцией — подтверждение", async () => {
    await openCard("registrar@demo.example", "ВХ-100/26");

    fireEvent.click(await screen.findByRole("button", { name: "Это дубль" }));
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
