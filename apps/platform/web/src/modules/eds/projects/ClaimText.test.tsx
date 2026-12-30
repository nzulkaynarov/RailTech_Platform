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
  const disputed = (amount: 1 | 2, status: "DELIVERED" | "SHIPPED" = "DELIVERED") => {
    const project = findProject("ПР-2026-097");
    const [first] = project?.lines ?? [];
    if (!project?.fulfillment || !first) throw new Error("no delivery in the mock project");
    writeProject({
      ...project,
      fulfillment: { ...project.fulfillment, status },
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

  it("одна претензия — «Закрыть претензию» главной кнопкой наверху, «Клиент принял» обычная", async () => {
    disputed(1);
    const step = await screen.findByTestId("project-next-step");
    const settle = within(step).getByRole("button", { name: "Закрыть претензию: Позиция 1" });
    expect(settle).toHaveClass("ant-btn-primary");
    expect(within(step).getByRole("button", { name: "Клиент принял" })).not.toHaveClass(
      "ant-btn-primary",
    );
    expect(screen.getAllByRole("button", { name: "Закрыть претензию: Позиция 1" })).toHaveLength(1);
    // one main button for the whole card: the claim
    expect([...document.querySelectorAll(".ant-btn-primary")]).toEqual([settle]);
  });

  it("проект «Выполнен» с открытой претензией говорит о ней", async () => {
    const project = findProject("ПР-2026-097");
    const [first] = project?.lines ?? [];
    const [invoice] = project?.invoices ?? [];
    if (!project || !first || !invoice) throw new Error("no lines or invoice in the mock project");
    writeProject({
      ...project,
      invoices: [{ ...invoice, status: "paid" }],
      act: { ...(project.act as NonNullable<typeof project.act>), status: "signed" },
      lines: [{ ...first, status: "disputed", record: null }],
    });
    signIn("supply@demo.example");
    renderAt(PR97);
    expect(await screen.findByText(/Осталась открытая претензия клиента/)).toBeVisible();
  });

  it("две претензии — закрываются у позиций, «Клиент принял» всё равно не главная", async () => {
    disputed(2);
    const step = await screen.findByTestId("project-next-step");
    expect(within(step).queryByRole("button", { name: /Закрыть претензию/ })).toBeNull();
    expect(within(step).getByRole("button", { name: "Клиент принял" })).not.toHaveClass(
      "ant-btn-primary",
    );
    expect(screen.getAllByRole("button", { name: /^Закрыть претензию:/ })).toHaveLength(2);
    // the text does not promise one button for two claims
    expect(step).toHaveTextContent("закрыть каждую претензию");
    expect(document.querySelectorAll(".ant-btn-primary").length).toBeLessThanOrEqual(1);
  });

  it("исполнение снова «Отгружено» — кнопка закрытия остаётся у позиции", async () => {
    disputed(1, "SHIPPED");
    const lines = await screen.findByRole("region", { name: "Строки поставки" });
    expect(
      await within(lines).findByRole("button", { name: "Закрыть претензию: Позиция 1" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Закрыть претензию: Позиция 1" })).toHaveLength(1);
    for (const accept of screen.queryAllByRole("button", { name: "Клиент принял" })) {
      expect(accept).not.toHaveClass("ant-btn-primary");
    }
  });
});
