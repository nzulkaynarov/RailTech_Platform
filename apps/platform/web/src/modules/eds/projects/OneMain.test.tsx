import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { findProject, toCard, writeProject } from "../../../mocks/fixtures/projects";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";
import { server } from "../../../test/server";
import type { ProjectCard } from "../../../shared/api/generated/model";

setupProjectTests();

const path = (number: string) => `/eds/projects/${encodeURIComponent(number)}`;
const primaries = () => [...document.querySelectorAll(".ant-btn-primary")];

/** Exactly one main button, and it can be pressed now. */
async function theMain(name: string | RegExp) {
  await waitFor(() => {
    expect(primaries()).toHaveLength(1);
    expect(primaries()[0]).toHaveAccessibleName(name);
    expect(primaries()[0]).toBeEnabled();
  });
}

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

  it.each([
    "manager@demo.example",
    "lawyer@demo.example",
    "accountant@demo.example",
    "director@demo.example",
  ])(
    "%s: отправленный акт — «Клиент принял», после выбора файла — «Прикрепить скан»",
    async (user) => {
      const project = findProject("ПР-2026-097");
      if (!project?.act) throw new Error("no act in the mock");
      writeProject({
        ...project,
        act: { ...project.act, status: "issued", sent_to_client_on: "2026-10-26" },
        invoices: [],
      });
      signIn(user);
      renderAt(path("ПР-2026-097"));
      await screen.findByRole("region", { name: "Документы проекта" });
      await theMain("Клиент принял");

      const scan = screen.getByRole("button", { name: /Прикрепить скан/ });
      const input = scan.closest("form")?.querySelector('input[type="file"]');
      if (!input) throw new Error("no file field");
      fireEvent.change(input, {
        target: { files: [new File(["%PDF-1.4"], "act.pdf", { type: "application/pdf" })] },
      });
      await theMain(/Прикрепить скан/);
    },
  );

  // goods on the way: the deal waits for a mark, the renewal of the contract for those who cannot mark
  const onTheWay = () => {
    const project = findProject("ПР-2026-097");
    if (!project?.fulfillment || !project.contract || !project.act) {
      throw new Error("no delivery in the mock");
    }
    writeProject({
      ...project,
      fulfillment: { ...project.fulfillment, status: "SHIPPED", delivered_at: null },
      contract: {
        ...project.contract,
        status: "signed",
        signed_at: "2026-10-20T10:00:00+05:00",
        term_declined_by: "client",
      },
      act: { ...project.act, status: "signed" },
      invoices: [],
      lines: [],
    });
  };

  it.each(["manager@demo.example", "accountant@demo.example", "lawyer@demo.example"])(
    "%s: товар в пути, отметки не его — главной остаётся «Продлить»",
    async (user) => {
      onTheWay();
      signIn(user);
      renderAt(path("ПР-2026-097"));
      await screen.findByRole("region", { name: "Документы проекта" });
      await theMain("Продлить");
    },
  );

  it("снабжение: товар в пути — главная отметка поставки, не «Продлить»", async () => {
    onTheWay();
    signIn("supply@demo.example");
    renderAt(path("ПР-2026-097"));
    const step = await screen.findByTestId("project-next-step");
    await waitFor(() => {
      expect(primaries()).toHaveLength(1);
    });
    expect(step).toContainElement(primaries()[0] as HTMLElement);
    expect(primaries()[0]).toBeEnabled();
  });

  // the setting «our signature before the client» is off: ERP offers both at once
  it("«Подписать от компании» вместе с «На согласование клиенту» — главная отправка", async () => {
    const project = findProject("ПР-2026-097");
    if (!project) throw new Error("no mock project");
    const card = toCard(project, true);
    const both: ProjectCard = {
      ...card,
      invoices: [],
      contract: {
        ...(card.contract as NonNullable<ProjectCard["contract"]>),
        status: "project",
        sent_to_client: false,
        actions: ["send_to_client", "withdraw"],
        term: null,
        remark: null,
        template: {
          id: 1,
          name: "Поставка",
          edition: 3,
          steps: [],
          actions: ["sign_ours"],
          deviation: "none",
          deviation_text: "",
          visas_required: false,
        },
      },
    };
    server.use(http.get("*/eds/projects/:ref", () => HttpResponse.json(both)));
    signIn("accountant@demo.example");
    renderAt(path("ПР-2026-097"));
    await screen.findByRole("button", { name: "Подписать от компании" });
    await theMain("На согласование клиенту");
  });

  it("замечания: набрано встречное предложение — главной становится его отправка", async () => {
    signIn("director@demo.example");
    renderAt(path("ПР-2026-112"));
    const block = await screen.findByTestId("contract-remark");
    fireEvent.click(within(block).getByRole("button", { name: "Ответить своей редакцией" }));
    await theMain(/^Принять/);
    const boxes = within(block).getAllByRole("textbox");
    fireEvent.change(boxes[boxes.length - 1] as HTMLElement, { target: { value: "30 %" } });
    await theMain("Отправить ответ");
  });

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
