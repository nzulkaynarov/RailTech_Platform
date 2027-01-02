import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createQueryClient, retryDelay, shouldRetry } from "../../app/queryClient";
import { ThrottleNotice } from "../../features/maintenance/ThrottleNotice";
import i18n from "../i18n";
import { QueryState } from "../ui/FormParts";
import { actionReason } from "./actionError";
import { ApiError, toApiError } from "./errors";
import { getGetQueueQueryKey } from "./generated/platform-bff";
import { http } from "./http";
import { lostWhatItShowed, resetThrottle, THROTTLE_RETRIES } from "./throttle";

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

  it.each<{ poll: number | false }>([{ poll: false }, { poll: 5_000 }])(
    "stops asking after the automatic repeats and waits for the button (poll: $poll)",
    async ({ poll }) => {
      const read = vi.fn<() => Promise<string>>().mockImplementation(() => Promise.reject(put()));
      function Page() {
        const query = useQuery({
          queryKey: getGetQueueQueryKey(),
          queryFn: read,
          refetchInterval: poll,
        });
        return (
          <QueryState query={query} labels={LABELS}>
            {(data) => <p>{data}</p>}
          </QueryState>
        );
      }
      render(
        <QueryClientProvider client={createQueryClient()}>
          <Page />
        </QueryClientProvider>,
      );
      // second by second: the screen is drawn between the steps, as in the browser
      const pass = async (seconds: number) => {
        for (let i = 0; i < seconds; i += 1) await act(() => vi.advanceTimersByTimeAsync(1_000));
      };
      await pass(200);
      const asked = read.mock.calls.length;
      expect(screen.getByText("Нажмите «Повторить».")).toBeInTheDocument();
      await pass(600);
      expect(read).toHaveBeenCalledTimes(asked);
      expect(asked).toBeLessThanOrEqual(2 * (THROTTLE_RETRIES + 1));

      read.mockImplementation(() => Promise.resolve("готово"));
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.getByText("готово")).toBeInTheDocument();
    },
  );

  it("loses what is shown to a failure, not to a wait", () => {
    const shown = { isError: true, data: "строки" };
    expect(lostWhatItShowed({ ...shown, error: put() })).toBe(false);
    expect(
      lostWhatItShowed({ ...shown, error: new ApiError(503, "BACKEND_UNAVAILABLE", "x") }),
    ).toBe(true);
    expect(lostWhatItShowed({ isError: true, error: put() })).toBe(true);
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
