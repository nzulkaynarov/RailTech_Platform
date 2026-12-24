import { waitFor } from "@testing-library/react";
import { expect } from "vitest";

/**
 * Список показал данные с новыми условиями (UX-1c, S8): при смене фильтра или вкладки прежние строки остаются на экране,
 * пока не придёт ответ (`DataBlock` с `aria-busy`). Проверки «этой строки больше нет» — после этого ожидания.
 */
export async function listSettled(): Promise<void> {
  await waitFor(() => {
    expect(document.querySelector(".pf-data-block[aria-busy]")).toBeNull();
  });
}

/**
 * Requests behind the buttons of `container` have finished: no button shows a spinner. A spinner is part of the accessible
 * name ("loading Save"), and the text of a server answer can appear one tick before the spinner goes (a mutation `onError`
 * runs before the mutation settles) — so wait for this before `getByRole("button", …)` that follows such a text.
 */
export async function buttonsSettled(container: HTMLElement = document.body): Promise<void> {
  await waitFor(() => {
    expect(container.querySelector(".ant-btn-loading, .ant-btn-loading-icon")).toBeNull();
  });
}
