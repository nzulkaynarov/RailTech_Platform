import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { I18nextProvider } from "react-i18next";
import { describe, expect, it } from "vitest";

import { server } from "../../test/server";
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
  const describeIt = (details: Record<string, unknown>, named = true) => {
    const { result } = renderHook(() => useDescribeAction("ui", { grantors: true }), { wrapper });
    const error = new ApiError(403, "FORBIDDEN", "x", "erp", details);
    if (named) error.whoCan = who;
    return result.current(error, false);
  };

  it("says the code's own reason first, then who can", async () => {
    const text = await describeIt({ reason: "settings_edit_required" });
    expect(text).toMatch(/^Настройки компании меняет тот, кому это поручено\. .*Анна Демова/);
    // the names say who can, not who keeps the page where the right is given
    expect(text).not.toContain("«Сотрудники»");
  });

  it("falls back to the generic text when the code has none", async () => {
    const text = await describeIt({});
    expect(text).toMatch(/^У вас нет такой возможности\. .*Анна Демова/);
  });

  const grantors = (people: { id: string; name: string }[]) => {
    server.use(http.get("*/me/capabilities", () => HttpResponse.json({ grantors: people })));
  };

  it("without names from the refusal, says who grants the capability after the reason", async () => {
    grantors(who);
    const text = await describeIt({ reason: "settings_edit_required" }, false);
    expect(text).toBe(
      "Настройки компании меняет тот, кому это поручено. Возможность выдают: Анна Демова.",
    );
  });

  it("with nobody to name, says where the right is given", async () => {
    grantors([]);
    const text = await describeIt({ reason: "settings_edit_required" }, false);
    expect(text).toBe(
      "Настройки компании меняет тот, кому это поручено. Право выдают на странице «Сотрудники».",
    );
  });
});
