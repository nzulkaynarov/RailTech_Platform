import { act, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useScreenSettled } from "../../shared/lib/useLateArrival";

function Probe({ active }: { active: boolean }) {
  return <p>{useScreenSettled(active) ? "settled" : "busy"}</p>;
}

const frame = () =>
  act(async () => {
    await new Promise((resolve) => window.requestAnimationFrame(resolve));
    await new Promise((resolve) => window.requestAnimationFrame(resolve));
  });

describe("useScreenSettled (НЕСТАБ-1)", () => {
  it("ждёт, пока в рабочей области исчезнет скелетон, и только тогда считает экран готовым", async () => {
    const main = document.createElement("main");
    main.id = "main-content";
    main.innerHTML = '<div data-pf-skeleton=""></div>';
    document.body.append(main);
    render(<Probe active />);
    await frame();
    expect(screen.getByText("busy")).toBeTruthy();
    main.innerHTML = "<p>данные</p>";
    await frame();
    expect(screen.getByText("settled")).toBeTruthy();
    main.remove();
  });

  it("не наблюдает за экраном, пока поздний баннер не нужен", async () => {
    const main = document.createElement("main");
    main.id = "main-content";
    document.body.append(main);
    render(<Probe active={false} />);
    await frame();
    expect(screen.getByText("busy")).toBeTruthy();
    main.remove();
  });
});
