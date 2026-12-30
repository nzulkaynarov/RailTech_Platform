import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { findProject, writeProject } from "../../../mocks/fixtures/projects";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

const path = (number: string) => `/eds/projects/${encodeURIComponent(number)}`;
const primaries = () => [...document.querySelectorAll(".ant-btn-primary")];

/** PR 97 with an unsent invoice, an issued act and `claims` disputed lines of three. */
function seed(claims: 1 | 2, shipment: "DELIVERED" | "SHIPPED" = "DELIVERED") {
  const project = findProject("ПР-2026-097");
  const [first] = project?.lines ?? [];
  const [invoice] = project?.invoices ?? [];
  if (!project?.fulfillment || !first || !invoice) throw new Error("no delivery in the mock");
  writeProject({
    ...project,
    fulfillment: { ...project.fulfillment, status: shipment },
    invoices: [{ ...invoice, status: "issued", sent_to_client: false }],
    lines: [1, 2, 3].map((line_no) => ({
      ...first,
      line_no,
      title: `Позиция ${String(line_no)}`,
      status: line_no <= claims ? "disputed" : "delivered",
      record: null,
    })),
  });
}

async function open(user: string) {
  signIn(user);
  renderAt(path("ПР-2026-097"));
  await screen.findByRole("region", { name: "Документы проекта" });
  await waitFor(() => {
    expect(primaries().length).toBeGreaterThan(0);
  });
}

/** WAY-OUT: the card has one main button, and it is one this viewer can press. */
describe("Проект: ровно одна главная кнопка", () => {
  it.each(["accountant@demo.example", "director@demo.example", "supply@demo.example"])(
    "%s: есть неотправленный счёт, акт и претензия",
    async (user) => {
      seed(1);
      await open(user);
      expect(primaries()).toHaveLength(1);
    },
  );

  it("бухгалтеру претензия не положена — главной остаётся отправка счёта", async () => {
    seed(1);
    await open("accountant@demo.example");
    expect(screen.queryByRole("button", { name: /^Закрыть претензию/ })).toBeNull();
    expect(primaries()[0]).toHaveAccessibleName(/сч[её]т/i);
  });

  it("две претензии — главная у первой позиции, одна", async () => {
    seed(2);
    await open("supply@demo.example");
    expect(primaries()).toHaveLength(1);
    expect(primaries()[0]).toHaveAccessibleName("Закрыть претензию: Позиция 1");
  });

  it("снова «Отгружено»: кнопки наверху нет — главная у позиции", async () => {
    seed(1, "SHIPPED");
    await open("supply@demo.example");
    const lines = await screen.findByRole("region", { name: "Строки поставки" });
    await waitFor(() => {
      expect(
        within(lines).getByRole("button", { name: "Закрыть претензию: Позиция 1" }),
      ).toHaveClass("ant-btn-primary");
    });
    expect(primaries()).toHaveLength(1);
  });

  it.each(["accountant@demo.example", "director@demo.example"])(
    "%s: отправленный акт ждёт скан или приёмку — главная одна",
    async (user) => {
      const project = findProject("ПР-2026-097");
      if (!project?.act) throw new Error("no act in the mock");
      writeProject({
        ...project,
        act: { ...project.act, status: "issued", sent_to_client_on: "2026-10-26" },
        invoices: project.invoices.map((i) => ({ ...i, sent_to_client: true })),
      });
      await open(user);
      expect(primaries()).toHaveLength(1);
    },
  );

  it("замечания клиента: кто может и ответить, и решить, видит одну главную — решение", async () => {
    signIn("director@demo.example");
    renderAt(path("ПР-2026-112"));
    const block = await screen.findByTestId("contract-remark");
    const agree = within(block).queryByRole("button", { name: "Согласен" });
    const accept = within(block).getByRole("button", { name: /^Принять/ });
    expect(accept).toHaveClass("ant-btn-primary");
    if (agree) expect(agree).not.toHaveClass("ant-btn-primary");
    expect(primaries()).toHaveLength(1);
  });
});
