import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { retryDelay, shouldRetry } from "../../app/queryClient";
import i18n from "../i18n";
import { QueryState } from "../ui/FormParts";
import { ThrottleNotice } from "../ui/ThrottleState";
import { actionReason } from "./actionError";
import { ApiError, toApiError } from "./errors";
import { getGetQueueQueryKey } from "./generated/platform-bff";
import { http } from "./http";
import { resetThrottle } from "./throttle";

const BODY = {
  code: "TOO_MANY_REQUESTS",
  message: "x",
  source: "erp",
  details: { reason: "user_throttled" },
};
const put = () => toApiError(429, BODY, "20");
const LABELS = {
  retry: "Повторить",
  loadError: { title: "Не загрузилось", text: "-" },
  unavailable: { title: "Сервис временно недоступен", text: "-" },
  forbidden: { title: "Нет доступа", text: "-" },
};

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  resetThrottle();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("too many requests", () => {
  it("is repeated after the named wait, not at once", () => {
    const error = put();
    expect(shouldRetry(0, error)).toBe(true);
    expect(shouldRetry(3, error)).toBe(false);
    expect(retryDelay(0, error)).toBe(20_000);
    // any other 429 is the limit of the action itself
    expect(shouldRetry(0, new ApiError(429, "TOO_MANY_REQUESTS", "x"))).toBe(false);
  });

  it("says the wait in the words of an action and of the shell", async () => {
    expect(actionReason(i18n.t, put(), "projects")).toContain("Подождите 20 с");
    vi.stubGlobal("fetch", () =>
      Promise.resolve(
        new Response(JSON.stringify(BODY), {
          status: 429,
          headers: { "content-type": "application/json", "retry-after": "20" },
        }),
      ),
    );
    render(<ThrottleNotice />);
    await act(() => http("/api/v1/queue", {}).catch(() => undefined));
    expect(screen.getByRole("status")).toHaveTextContent("Подождите 20 с");
    act(() => {
      vi.advanceTimersByTime(5_000);
    });
    expect(screen.getByRole("status")).toHaveTextContent("Подождите 15 с");
    act(() => {
      vi.advanceTimersByTime(15_000);
    });
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("shows the reason on the page and reads again by itself", async () => {
    const read = vi
      .fn<() => Promise<string>>()
      .mockRejectedValueOnce(put())
      .mockResolvedValue("готово");
    function Page() {
      const query = useQuery({ queryKey: getGetQueueQueryKey(), queryFn: read, retry: false });
      return (
        <QueryState query={query} labels={LABELS}>
          {(data) => <p>{data}</p>}
        </QueryState>
      );
    }
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Page />
      </QueryClientProvider>,
    );
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText("Слишком много запросов за минуту")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(19_000));
    expect(read).toHaveBeenCalledTimes(1);
    await act(() => vi.advanceTimersByTimeAsync(1_500));
    expect(screen.getByText("готово")).toBeInTheDocument();
  });

  it("keeps what is shown when a re-read is put off", () => {
    render(
      <QueryState
        query={{ isPending: false, isError: true, error: put(), data: "строки", refetch: vi.fn() }}
        labels={LABELS}
      >
        {(data) => <p>{data}</p>}
      </QueryState>,
    );
    expect(screen.getByText("строки")).toBeInTheDocument();
  });
});
