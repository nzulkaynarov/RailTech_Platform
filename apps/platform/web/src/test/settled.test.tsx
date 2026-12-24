import { render, screen } from "@testing-library/react";
import { Button } from "antd";
import { describe, expect, it } from "vitest";

import { AppProviders } from "../app/providers";
import { createQueryClient } from "../app/queryClient";
import { buttonsSettled } from "./settled";

const button = (loading: boolean) => (
  <AppProviders queryClient={createQueryClient()}>
    <Button loading={loading}>Save</Button>
  </AppProviders>
);

describe("a button after its request", () => {
  // Fails without `finishSpinnerLeaves` (test setup): jsdom keeps the leaving spinner, the name stays "loading…Save"
  it("loses the spinner and is found by its own name again", async () => {
    const view = render(button(false));
    view.rerender(button(true));
    expect(await screen.findByRole("button", { name: /^loading\s*Save$/ })).toBeVisible();

    view.rerender(button(false));

    expect(await screen.findByRole("button", { name: "Save" })).toBeVisible();
  });

  it("is not settled while the spinner is on: `buttonsSettled` waits for it", async () => {
    const view = render(button(true));
    let settled = false;
    const waiting = buttonsSettled().then(() => {
      settled = true;
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(settled).toBe(false);

    view.rerender(button(false));
    await waiting;

    expect(screen.getByRole("button", { name: "Save" })).toBeVisible();
  });
});
