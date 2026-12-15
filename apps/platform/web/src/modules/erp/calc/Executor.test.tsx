import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderAt, setupCalcTests, signIn } from "../../../test/calcKit";

setupCalcTests();

/** Названия в открытом списке (закрытые списки antd остаются в DOM скрытыми). */
function shownOptions(): string[] {
  return Array.from(
    document.querySelectorAll(".ant-select-dropdown:not(.ant-select-dropdown-hidden) [title]"),
  ).map((node) => node.getAttribute("title") ?? "");
}

describe("Исполнитель заявки (REQ-EXECUTOR)", () => {
  it("карточка заявки показывает исполнителя; «Передать коллеге» открывает выбор без окна подтверждения", async () => {
    signIn("universal@demo.example");
    renderAt(`/erp/calc/${encodeURIComponent("ЗВ-2026-120")}`);
    const holder = await screen.findByTestId("request-executor");
    expect(await within(holder).findByText("Мария Продавцова")).toBeVisible();
    fireEvent.click(within(holder).getByRole("button", { name: "Передать коллеге" }));
    fireEvent.click(await screen.findByTitle("Алексей Менеджеров"));
    await waitFor(() => {
      expect(
        within(screen.getByTestId("request-executor")).getByText("Алексей Менеджеров"),
      ).toBeVisible();
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Передать коллеге" })).toBeVisible();
  });

  it("в списке нет нынешнего исполнителя", async () => {
    signIn("universal@demo.example");
    renderAt(`/erp/calc/${encodeURIComponent("ЗВ-2026-120")}`);
    const holder = await screen.findByTestId("request-executor");
    fireEvent.click(await within(holder).findByRole("button", { name: "Передать коллеге" }));
    await waitFor(() => {
      expect(shownOptions()).toContain("Олег Заявкин");
    });
    expect(shownOptions()).not.toContain("Мария Продавцова"); // нынешний исполнитель не предлагается
    fireEvent.click(await screen.findByTitle("Олег Заявкин"));
    await waitFor(() => {
      expect(
        within(screen.getByTestId("request-executor")).getByText("Олег Заявкин"),
      ).toBeVisible();
    });
    fireEvent.click(screen.getByRole("button", { name: "Передать коллеге" }));
    await waitFor(() => {
      expect(shownOptions()).toContain("Алексей Менеджеров");
    });
    expect(shownOptions()).not.toContain("Олег Заявкин");
  });

  it("заявка с расчётом: исполнитель в шапке; без права кнопки «Передать коллеге» нет", async () => {
    signIn("accountant@demo.example");
    renderAt(`/erp/calc/${encodeURIComponent("ЗВ-2026-101")}`);
    const holder = await screen.findByTestId("request-executor");
    expect(holder).toHaveTextContent("Исполнитель:");
    expect(within(holder).queryByRole("button", { name: "Передать коллеге" })).toBeNull();
  });
});
