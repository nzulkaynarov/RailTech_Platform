import { fireEvent, waitFor, within } from "@testing-library/react";

/** Нажать главную кнопку открытого окна подтверждения. */
export async function confirmDialog(): Promise<void> {
  const button = await waitFor(() => {
    const found = document.querySelector<HTMLElement>(".ant-modal-confirm-btns .ant-btn-primary");
    if (!found) throw new Error("нет окна подтверждения");
    return found;
  });
  fireEvent.click(button);
}

/** Окно «Отправить клиенту?» (`SendQuoteDialog`): нажать «Отправить». */
export async function confirmSend(): Promise<void> {
  const dialog = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('[role="dialog"]');
    if (!found) throw new Error("нет окна отправки");
    return found;
  });
  const button = within(dialog).getByRole("button", { name: "Отправить" });
  fireEvent.click(button);
}
