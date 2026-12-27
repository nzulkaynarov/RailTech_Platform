import { act, render } from "@testing-library/react";
import { App as AntApp } from "antd";
import { useEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../i18n";
import { NotifyProvider, useNotify, type Notify } from "./NotifyProvider";
import { HELD_ATTRIBUTE } from "./phoneToasts";

const layer: { notify?: Notify } = {};
function Grab() {
  const notify = useNotify();
  useEffect(() => {
    layer.notify = notify;
  }, [notify]);
  return null;
}

const frame = () =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(50);
  });

function openWindow(): HTMLElement {
  const dialog = document.createElement("div");
  dialog.setAttribute("role", "dialog");
  dialog.getClientRects = () => [new DOMRect(0, 0, 1, 1)] as unknown as DOMRectList;
  document.body.append(dialog);
  return dialog;
}

describe("toasts on a phone and an open window", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query === "(max-width: 767px)",
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
    }));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("holds the stack and its timers while the window is open, then lets it run", async () => {
    const onClose = vi.fn();
    render(
      <AntApp>
        <NotifyProvider>
          <Grab />
        </NotifyProvider>
      </AntApp>,
    );
    const dialog = openWindow();
    await frame();
    expect(document.documentElement.hasAttribute(HELD_ATTRIBUTE)).toBe(true);

    act(() => {
      layer.notify?.push({ key: "a", title: "Новое", duration: 5, onClose });
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000);
    });
    expect(onClose).not.toHaveBeenCalled();

    dialog.remove();
    await frame();
    expect(document.documentElement.hasAttribute(HELD_ATTRIBUTE)).toBe(false);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6_000);
    });
    expect(onClose).toHaveBeenCalled();
  });
});
