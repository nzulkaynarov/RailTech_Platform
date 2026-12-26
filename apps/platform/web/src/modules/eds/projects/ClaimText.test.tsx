import { screen, waitFor } from "@testing-library/react";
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
