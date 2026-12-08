import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderUi } from "../../../test/renderUi";
import { ClosedNote } from "./ClosedNote";

describe("ClosedNote: итог закрытого лида", () => {
  it("отказ без пометок — «Закрыт · Отказ»", () => {
    renderUi(<ClosedNote status="lost" />);
    expect(screen.getByTestId("lead-closed")).toHaveTextContent("Закрыт · Отказ");
  });

  it("отказ с причиной — «Закрыт · Отказ · Нет бюджета»; у спама причину не показываем", () => {
    renderUi(<ClosedNote status="lost" lostReason="Нет бюджета" />);
    expect(screen.getByTestId("lead-closed")).toHaveTextContent("Закрыт · Отказ · Нет бюджета");
    renderUi(<ClosedNote status="lost" discarded="spam" lostReason="Нет бюджета" />);
    expect(screen.getAllByTestId("lead-closed")[1]).toHaveTextContent(/^Закрыт · Спам$/);
  });

  it("спам — «Закрыт · Спам», без «Отказ»", () => {
    renderUi(<ClosedNote status="lost" discarded="spam" />);
    const note = screen.getByTestId("lead-closed");
    expect(note).toHaveTextContent("Закрыт · Спам");
    expect(note).not.toHaveTextContent("Отказ");
  });

  it("тест — «Закрыт · Тест»", () => {
    renderUi(<ClosedNote status="lost" discarded="test" />);
    expect(screen.getByTestId("lead-closed")).toHaveTextContent("Закрыт · Тест");
  });

  it("дубль — «Закрыт · Дубль · L-2049» со ссылкой на оставшийся лид", () => {
    renderUi(<ClosedNote status="lost" discarded="duplicate" duplicateOf="L-2049" />);
    const note = screen.getByTestId("lead-closed");
    expect(note).toHaveTextContent("Закрыт · Дубль · L-2049");
    expect(screen.getByRole("link", { name: "L-2049" })).toHaveAttribute(
      "href",
      "/crm/leads?lead=L-2049&panel=open&tab=lead",
    );
  });

  it("ЛП-1 — «Закрыт · Передан как партнёр», без «Отказ»", () => {
    renderUi(<ClosedNote status="lost" partnerApplication={17} />);
    const note = screen.getByTestId("lead-closed");
    expect(note).toHaveTextContent("Закрыт · Передан как партнёр");
    expect(note).not.toHaveTextContent("Отказ");
  });
});
