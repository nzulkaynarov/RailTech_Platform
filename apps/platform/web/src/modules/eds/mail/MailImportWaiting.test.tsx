import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { InboundMail } from "../../../shared/api/generated/model";
import { MailImport } from "./MailImport";
import { GIVE_UP_MS, POLL_MS } from "./mailModel";

vi.mock("../../../app/auth/useAuth", () => ({
  useAuth: () => ({ me: { id: "5", modules: [], access: {} } }),
}));

const pending = { id: 18, import_id: "3f6c9b2e-41a7-4d85-9e0b-7c2a5d8f1b64", import_number: null };

function mount(reload: () => void) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MailImport mail={pending as unknown as InboundMail} reload={reload} showButton />
    </QueryClientProvider>,
  );
}

describe("Письмо в импорте без номера: опрос и честная ошибка (G6)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("пока номера нет: «Импорт создаётся…», карточка сама перечитывается каждые несколько секунд", () => {
    const reload = vi.fn();
    mount(reload);
    expect(screen.getByRole("status")).toHaveTextContent("Импорт создаётся…");
    expect(screen.queryByText(/появится через минуту/)).toBeNull();
    act(() => {
      vi.advanceTimersByTime(POLL_MS * 3);
    });
    expect(reload).toHaveBeenCalledTimes(3);
  });

  it("через минуту без номера — ошибка словами, опрос остановлен, «Обновить» остаётся", () => {
    const reload = vi.fn();
    mount(reload);
    act(() => {
      vi.advanceTimersByTime(GIVE_UP_MS + 1);
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Номер импорта не появился за минуту");
    expect(screen.getByRole("button", { name: "Обновить" })).toBeVisible();
    const calls = reload.mock.calls.length;
    act(() => {
      vi.advanceTimersByTime(POLL_MS * 5);
    });
    expect(reload).toHaveBeenCalledTimes(calls);
  });
});
