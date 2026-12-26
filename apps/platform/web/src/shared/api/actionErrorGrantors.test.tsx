import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { I18nextProvider } from "react-i18next";
import { describe, expect, it } from "vitest";

import i18n from "../i18n";
import { useDescribeAction } from "./actionError";
import { ApiError } from "./errors";

const wrapper = ({ children }: { children: ReactNode }) => (
  <I18nextProvider i18n={i18n}>
    <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
  </I18nextProvider>
);

describe("a refusal that names who grants the right", () => {
  const who = [{ id: "3", name: "Анна Демова" }];
  const describeIt = (details: Record<string, unknown>) => {
    const { result } = renderHook(() => useDescribeAction("ui", { grantors: true }), { wrapper });
    const error = new ApiError(403, "FORBIDDEN", "x", "erp", details);
    error.whoCan = who;
    return result.current(error, false);
  };

  it("says the code's own reason first, then who can", async () => {
    const text = await describeIt({ reason: "settings_edit_required" });
    expect(text).toMatch(/^Настройки компании меняет тот, кому это поручено\. .*Анна Демова/);
  });

  it("falls back to the generic text when the code has none", async () => {
    const text = await describeIt({});
    expect(text).toMatch(/^У вас нет такой возможности\. .*Анна Демова/);
  });
});
