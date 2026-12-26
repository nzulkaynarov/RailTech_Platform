import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import "../../../shared/i18n";
import { AwaitingLine } from "./AwaitingLine";

const names = Array.from({ length: 12 }, (_, i) => `Сотрудник ${String(i + 1)}`);

describe("«Ждём» по договору", () => {
  it("до трёх имён — одной строкой без кнопки", () => {
    render(<AwaitingLine what="Ждём: визы" names={names.slice(0, 3)} />);
    const line = screen.getByTestId("project-awaiting");
    expect(line).toHaveTextContent("Ждём: визы — Сотрудник 1, Сотрудник 2, Сотрудник 3");
    expect(within(line).queryByRole("button")).toBeNull();
  });

  it("четыре имени — три и «и ещё 1»", () => {
    render(<AwaitingLine what="Ждём: визы" names={names.slice(0, 4)} />);
    const line = screen.getByTestId("project-awaiting");
    expect(line).not.toHaveTextContent("Сотрудник 4");
    expect(within(line).getByRole("button", { name: "и ещё 1" })).toBeInTheDocument();
  });

  it("длинный список — три имени и «и ещё N», полный список раскрывается и сворачивается", () => {
    render(<AwaitingLine what="Ждём: визы" names={names} />);
    const line = screen.getByTestId("project-awaiting");
    expect(line).toHaveTextContent("Ждём: визы — Сотрудник 1, Сотрудник 2, Сотрудник 3");
    expect(line).not.toHaveTextContent("Сотрудник 4");
    expect(line).toHaveAttribute("title", names.join(", "));
    fireEvent.click(within(line).getByRole("button", { name: "и ещё 9" }));
    expect(line).toHaveTextContent("Сотрудник 12");
    fireEvent.click(within(line).getByRole("button", { name: "свернуть" }));
    expect(line).not.toHaveTextContent("Сотрудник 12");
  });

  it("без имён — только шаг", () => {
    render(<AwaitingLine what="Ждём: согласие клиента" names={[]} />);
    expect(screen.getByTestId("project-awaiting")).toHaveTextContent("Ждём: согласие клиента");
  });
});

describe("SIGN-NEXT-1: чья подпись", () => {
  it("шаг подписи называет подписанта, кнопка стоит рядом", () => {
    render(
      <AwaitingLine
        what="Ждём: подпись"
        names={names.slice(0, 1)}
        signing
        action={<button type="button">Подписать</button>}
      />,
    );
    expect(screen.getByTestId("project-awaiting")).toHaveTextContent("Ждём подпись: Сотрудник 1");
    expect(screen.getByRole("button", { name: "Подписать" })).toBeInTheDocument();
  });

  it("на визе отсутствующего назван заместитель", () => {
    render(<AwaitingLine what="Ждём: визы" names={["Первый"]} deputies={[{ name: "Второй" }]} />);
    expect(screen.getByTestId("project-awaiting")).toHaveTextContent(
      "Ждём: визы — Первый или заместитель: Второй",
    );
  });
});
