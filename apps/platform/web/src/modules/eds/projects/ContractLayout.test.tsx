import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it } from "vitest";

import { readProjects, writeProject } from "../../../mocks/fixtures/projects";
import type { ProjectCard } from "../../../shared/api/generated/model";
import i18n from "../../../shared/i18n";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";
import { server } from "../../../test/server";
import { setViewportWidth } from "../../../test/viewport";

setupProjectTests();
afterEach(async () => {
  setViewportWidth(1024);
  await i18n.changeLanguage("ru");
});

const PATH = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;

async function open(n: number) {
  renderAt(PATH(n));
  return await screen.findByRole("region", { name: /Документы проекта|Project documents/ });
}

/** Ответ карточки с правкой поверх мока: получатели и замечания, которых мок сам не отдаёт. */
async function patchCard(n: number, patch: (card: ProjectCard) => ProjectCard) {
  const url = new URL(`/api/v1/eds${PATH(n).slice(4)}`, location.href);
  const response = await fetch(url);
  const body = (await response.json()) as ProjectCard;
  expect(response.status, JSON.stringify(body).slice(0, 200)).toBe(200);
  const card = patch(body);
  server.use(http.get("*/api/v1/eds/projects/:ref", () => HttpResponse.json(card)));
}

const receives = (title: string) => ({
  template: "letter.contract",
  code: "letter.contract",
  title,
  recipients: [
    { name: "Азамат Тестов", address: "demo@example.test", channels: ["email" as const] },
  ],
  reaches_nobody: false,
  unreachable: [],
  attachment_pdf: false,
});

function withRemark(): void {
  const project = readProjects().find((p) => p.id === 105);
  if (!project?.contract) throw new Error("fixture");
  writeProject({
    ...project,
    contract: {
      ...project.contract,
      remark: {
        id: 1,
        edition: 1,
        received_at: "2026-11-26T10:02:00+05:00",
        author_name: "Ш. Юсупов",
        comment: "Бюджет закрыт, половину сразу не проведём.",
        file_name: "",
        has_file: false,
        deciders: [{ id: 9, name: "Д. Назаров" }],
        summary: { changed: ["2.2"], added: [], removed: [], total: 1, comparable: true },
        items: [
          {
            point: "2.2",
            kind: "changed",
            ours: "Предоплата 50 %",
            theirs: "Предоплата 30 %",
            segments: [
              { op: "equal", text: "Предоплата " },
              { op: "del", text: "50" },
              { op: "ins", text: "30" },
              { op: "equal", text: " %" },
            ],
          },
        ],
        votes: [
          {
            user: { id: 11, name: "Сотрудник Первый" },
            agree: false,
            comment: "Пеню оставляем",
            at: "2026-11-26T10:40:00+05:00",
          },
        ],
      },
      remark_awaiting: [],
    },
  });
}

const follows = (a: HTMLElement, b: HTMLElement) =>
  (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;

describe("Договор в карточке проекта (UI-LAYOUT-3)", () => {
  it("черновик: «На подпись» первой, затем оригинал, отмена последней", async () => {
    const found = readProjects().find((p) => p.id === 111);
    if (!found?.contract) throw new Error("fixture");
    writeProject({ ...found, contract: { ...found.contract, visas: "none" } });
    signIn("accountant@demo.example");
    const panel = await open(111);
    const sign = await within(panel).findByRole("button", { name: "На подпись" });
    const original = within(panel).getByRole("button", { name: "Внести подписанный оригинал" });
    const cancel = within(panel).getByRole("button", { name: "Отменить договор…" });
    expect(follows(sign, original)).toBe(true);
    expect(follows(original, cancel)).toBe(true);
    // шаг вперёд и оригинал — один ряд: одна ширина на любом экране
    expect(sign.closest(".pf-fp-actions")).toBe(original.closest(".pf-fp-actions"));
    // отмена не в одном ряду с шагом вперёд
    expect(sign.closest(".pf-fp-actions")).not.toBe(cancel.closest(".pf-fp-actions"));
  });

  it("шаг формой и «Внести подписанный оригинал» разделены линией", async () => {
    signIn("accountant@demo.example");
    const panel = await open(105);
    const agreed = await within(panel).findByRole("button", {
      name: "Отметить: согласован клиентом",
    });
    const original = within(panel).getByRole("button", { name: "Внести подписанный оригинал" });
    const line = within(panel)
      .getAllByRole("separator")
      .find((el) => follows(agreed, el) && follows(el, original));
    expect(line).toBeDefined();
  });

  it("телефон: пункты замечаний блоками с подписями и правками, без «Столбцов»", async () => {
    setViewportWidth(390);
    withRemark();
    signIn("director@demo.example");
    const block = await within(await open(105)).findByTestId("contract-remark");
    const cards = within(block).getByRole("list", { name: "Что изменилось" });
    expect(within(block).queryByRole("table")).toBeNull();
    expect(within(block).queryByRole("button", { name: "Столбцы" })).toBeNull();
    const terms = within(cards)
      .getAllByRole("term")
      .map((term) => term.textContent);
    expect(terms.slice(1)).toEqual(["Наша редакция", "Редакция контрагента"]);
    expect(within(cards).getByText("50").tagName).toBe("DEL");
    expect(within(cards).getByText("30").tagName).toBe("INS");
    for (const value of within(cards).getAllByRole("definition")) {
      expect(value).toHaveClass("pf-dt-card-wide");
    }
  });

  it("«Клиенту уйдёт» стоит у кнопки, которая отправляет", async () => {
    withRemark();
    signIn("director@demo.example");
    await patchCard(105, (card) => ({
      ...card,
      client_receives: {
        ...card.client_receives,
        remark_accept: receives("Договор будет выставлен на подписание"),
        remark_answer: receives("Ответ на ваши замечания"),
      },
    }));
    const block = await within(await open(105)).findByTestId("contract-remark");
    const accept = within(block).getByRole("button", { name: "Принять редакцию контрагента" });
    const notes = () => within(block).getAllByTestId("client-receives");
    expect(notes()).toHaveLength(1);
    expect(accept.closest(".pf-fp-actions-long")?.previousElementSibling ?? null).toBe(notes()[0]);

    fireEvent.click(within(block).getByRole("button", { name: "Ответить своей редакцией" }));
    const send = within(block).getByRole("button", { name: "Отправить ответ" });
    await waitFor(() => {
      expect(notes()).toHaveLength(2);
    });
    expect(send.closest(".pf-fp-actions")?.previousElementSibling ?? null).toBe(notes()[1]);
    expect(notes()[1]).toHaveTextContent("Ответ на ваши замечания");
  });

  it.each(["en", "uz"])("%s: статус отгрузки и строки поставки не по-русски", async (lang) => {
    signIn("director@demo.example");
    await patchCard(105, (card) => ({
      ...card,
      fulfillment: {
        status: "PENDING",
        status_name: "Ожидает отгрузки",
        expected_delivery_date: null,
        shipped_at: null,
        delivered_at: null,
        accepted_at: null,
        tracking_number: null,
        carrier: null,
        actions: [],
        goods_not_shipped: false,
        proof_name: null,
        proof_url: null,
      },
      delivery_lines: [
        {
          line_no: 1,
          title: "Relay",
          quantity: null,
          unit: "",
          status: "assembling",
          eta: null,
          shipped_at: null,
          tracking: "",
          actions: [],
          client_record: null,
        },
      ],
    }));
    renderAt(PATH(105));
    await screen.findByText("Ожидает отгрузки");
    await act(() => i18n.changeLanguage(lang));
    const expected =
      lang === "en"
        ? ["Awaiting shipment", "Being assembled"]
        : ["Jönatiş kutilmoqda", "Butlanmoqda"];
    for (const word of expected) expect(await screen.findByText(word)).toBeVisible();
    expect(screen.queryByText("Ожидает отгрузки")).toBeNull();
    expect(screen.queryByText("Комплектуется")).toBeNull();
  });

  it("en: видимая подпись кнопки счёта и акта целиком входит в её имя", async () => {
    for (const lang of ["ru", "en", "uz"]) {
      for (const [label, action] of [
        ["projects:invoice.sendLabel", "payments:send.submit"],
        ["projects:invoice.resendLabel", "payments:send.resubmit"],
        ["projects:act.send.sendLabel", "payments:send.submit"],
        ["projects:act.send.resendLabel", "payments:send.resubmit"],
      ] as const) {
        await act(() => i18n.changeLanguage(lang));
        const name = i18n.t(label, { number: "7" }).toLowerCase();
        expect(name).toContain(i18n.t(action).toLowerCase());
      }
    }
  });
});
