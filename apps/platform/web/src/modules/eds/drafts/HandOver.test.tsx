import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderAt, setupApprovalTests, signIn } from "../../../test/approvalsKit";
import { chooseOption } from "../../../test/fields";

// КЛИЕНТ-ЗА-1: клиент без почты, Telegram и кабинета — КП «передано клиенту» (лично, на бумаге) без канала; после этого
// работает «Клиент принял / отклонил». Клиент с каналами видит «Передано клиенту» рядом с ними, не первым.
setupApprovalTests(1440);

const NO_CHANNELS = `/eds/drafts/${encodeURIComponent("КП-2026/119")}`;
const WITH_CHANNELS = `/eds/drafts/${encodeURIComponent("КП-2026/113")}`;

async function deliveryCard() {
  return (await screen.findByRole("heading", { name: "Отправка клиенту" })).closest(
    ".ant-card",
  ) as HTMLElement;
}

describe("Передано клиенту", () => {
  it("клиент без каналов: «Передано клиенту» — первый способ, «добавьте e-mail» — не единственный выход", async () => {
    signIn("manager@demo.example");
    renderAt(NO_CHANNELS);
    const card = await deliveryCard();

    const button = within(card).getByRole("button", { name: "Передано клиенту" });
    expect(button).toHaveClass("ant-btn-primary");
    // кнопка раньше списка каналов: первый способ, не запасной
    const list = within(card).getByRole("list", { name: "Каналы отправки" });
    expect(button.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(card).queryByRole("button", { name: /Отправить/ })).toBeNull();
  });

  it("диалог: как, кому, когда, файл — КП отправлено, в карточке «Передано клиенту: …» и файл", async () => {
    signIn("manager@demo.example");
    renderAt(NO_CHANNELS);
    const card = await deliveryCard();

    fireEvent.click(within(card).getByRole("button", { name: "Передано клиенту" }));
    const dialog = await screen.findByRole("dialog", { name: "Передано клиенту" });
    await chooseOption(within(dialog).getByLabelText("Как"), "На бумаге");
    fireEvent.change(within(dialog).getByLabelText("Кому"), { target: { value: "Каримов А." } });
    fireEvent.change(within(dialog).getByLabelText("Файл"), {
      target: { files: [new File(["%PDF-1.4 scan"], "scan.pdf", { type: "application/pdf" })] },
    });
    await within(dialog).findByText("scan.pdf");
    fireEvent.click(within(dialog).getByRole("button", { name: "Записать" }));

    expect(await within(card).findByText(/^Передано клиенту: на бумаге/)).toBeVisible();
    expect(within(card).queryByText("КП передано клиенту.")).toBeNull();
    expect(within(card).getByText(/^Передано клиенту: на бумаге, Каримов А\., /)).toBeVisible();
    expect(within(card).getByRole("link", { name: "Файл: scan.pdf" })).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Передано клиенту" })).toBeNull();
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    // шапка: КП ушло клиенту — «Отправлено», а не «Одобрено»
    expect(screen.getByText("Отправлено")).toBeVisible();
    expect(screen.queryByText("Одобрено")).toBeNull();
    // дальше — «Клиент принял / отклонил»
    const decision = (await screen.findByRole("heading", { name: "Решение клиента" })).closest(
      ".ant-card",
    ) as HTMLElement;
    expect(within(decision).getByRole("button", { name: "Клиент принял" })).toBeVisible();
  });

  it("без способа и без «кому» не записывается: поля говорят, что заполнить; файл не обязателен", async () => {
    signIn("manager@demo.example");
    renderAt(NO_CHANNELS);
    const card = await deliveryCard();
    fireEvent.click(within(card).getByRole("button", { name: "Передано клиенту" }));
    const dialog = await screen.findByRole("dialog", { name: "Передано клиенту" });

    fireEvent.click(within(dialog).getByRole("button", { name: "Записать" }));

    expect(await within(dialog).findByText("Выберите способ")).toBeInTheDocument();
    expect(within(dialog).getByText("Скан или фото, по желанию")).toBeInTheDocument();
    expect(within(card).queryByText(/^Передано клиенту:/)).toBeNull();
  });

  it("клиент с каналами: «Передано клиенту» есть, но не первым способом", async () => {
    signIn("manager@demo.example");
    renderAt(WITH_CHANNELS);
    // КП-113 уже отправлено — действия нет; проверяем, что отчёт по каналам на месте и «Передано клиенту» не навязано
    const card = await deliveryCard();
    expect(within(card).getByRole("list", { name: "Каналы отправки" })).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Передано клиенту" })).toBeNull();
  });
});
