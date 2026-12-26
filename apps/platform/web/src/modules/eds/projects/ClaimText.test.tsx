import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { findProject, writeProject } from "../../../mocks/fixtures/projects";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

const PR97 = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

/** CLAIM-LATE-2: претензия, поданная клиентом в Кабинете, читается на карточке проекта у позиции. */
describe("Проект: претензия клиента из кабинета", () => {
  it("текст, дата и кто подал стоят у позиции", async () => {
    const project = findProject("ПР-2026-097");
    const [first, ...rest] = project?.lines ?? [];
    if (!project || !first) throw new Error("no lines in the mock project");
    writeProject({
      ...project,
      lines: [
        {
          ...first,
          status: "disputed",
          record: {
            kind: "",
            recorded_by_name: "",
            channel: "phone",
            counterparty_person: "",
            occurred_on: null,
            evidence_name: "",
            claim: "Два светофора с трещиной",
            claimed_at: "2026-10-28T10:00:00+05:00",
            resolution: "",
            resolution_note: "",
            settled_by_name: "",
          },
        },
        ...rest,
      ],
    });
    signIn("supply@demo.example");
    renderAt(PR97);

    const lines = await screen.findByRole("region", { name: "Строки поставки" });
    await waitFor(() => {
      expect(lines).toHaveTextContent("Претензия: Два светофора с трещиной");
    });
    expect(lines).toHaveTextContent(/Подал клиент в кабинете · 28\.10\.2026/);
    expect(lines).not.toHaveTextContent("отметил");
  });
});

/** CLAIM-LATE-3: пока претензия открыта, главное действие «Исполнения» — она, а не «Клиент принял». */
describe("Проект: главное действие при открытой претензии", () => {
  const disputed = (amount: 1 | 2) => {
    const project = findProject("ПР-2026-097");
    const [first] = project?.lines ?? [];
    if (!project?.fulfillment || !first) throw new Error("no delivery in the mock project");
    writeProject({
      ...project,
      fulfillment: { ...project.fulfillment, status: "DELIVERED" },
      lines: [1, 2, 3].map((line_no) => ({
        ...first,
        line_no,
        title: `Позиция ${String(line_no)}`,
        status: line_no <= amount ? "disputed" : "delivered",
        record: null,
      })),
    });
    signIn("supply@demo.example");
    renderAt(PR97);
  };

  it("одна претензия — «Претензия закрыта» главной кнопкой наверху, «Клиент принял» обычная", async () => {
    disputed(1);
    const step = await screen.findByTestId("project-next-step");
    const settle = within(step).getByRole("button", { name: "Претензия закрыта: Позиция 1" });
    expect(settle).toHaveClass("ant-btn-primary");
    expect(within(step).getByRole("button", { name: "Клиент принял" })).not.toHaveClass(
      "ant-btn-primary",
    );
    expect(screen.getAllByRole("button", { name: "Претензия закрыта: Позиция 1" })).toHaveLength(1);
  });

  it("две претензии — закрываются у позиций, «Клиент принял» всё равно не главная", async () => {
    disputed(2);
    const step = await screen.findByTestId("project-next-step");
    expect(within(step).queryByRole("button", { name: /Претензия закрыта/ })).toBeNull();
    expect(within(step).getByRole("button", { name: "Клиент принял" })).not.toHaveClass(
      "ant-btn-primary",
    );
    expect(screen.getAllByRole("button", { name: /^Претензия закрыта:/ })).toHaveLength(2);
  });
});
