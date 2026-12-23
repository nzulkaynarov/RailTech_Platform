import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { chooseOption } from "../../../test/fields";
import { readProjects, writeProject } from "../../../mocks/fixtures/projects";
import { server } from "../../../test/server";
import { renderAt, setupProjectTests, signIn } from "../../../test/projectsKit";

setupProjectTests();

const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;
const OPEN = "Записать отказ клиента от продления";
const PERSON = "Кто со стороны клиента";
const FIRST = "Юсупова Нигора, юрист снабжения";
const SECOND = "Каримов Алишер, главный инженер";

/** Карточка проекта по его названию: документы нужной сделки, а не оставшейся на экране прежней. */
async function card(n: number): Promise<HTMLElement> {
  await screen.findByRole("heading", { level: 1, name: new RegExp(`ПР-2026-0${String(n)}`) });
  return screen.findByRole("region", { name: "Документы проекта" });
}

async function declineForm(panel: HTMLElement) {
  const toggle = await within(panel).findByRole("button", { name: OPEN });
  if (toggle.getAttribute("aria-expanded") !== "true") fireEvent.click(toggle);
  return within(panel).findByRole("form", { name: /отказ/i });
}

describe("Введённое в форме остаётся у своей записи", () => {
  it("отказ клиента от продления: лицо из одного договора не переходит в другой", async () => {
    signIn("director@demo.example");
    const sent: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.method === "POST")
        void request
          .clone()
          .text()
          .then((body) => sent.push(body));
    });
    const { router } = renderAt(PR(98));
    const go = async (n: number) => {
      await act(() => router.navigate(PR(n)));
      return card(n);
    };
    // Второй проект уже открывали: его карточка есть в кэше, и переход не проходит через заглушку загрузки
    await card(98);

    const first = await declineForm(await go(97));
    fireEvent.change(within(first).getByLabelText(PERSON), { target: { value: FIRST } });
    fireEvent.click(within(first).getByRole("button", { name: "Отмена" }));

    const panel = await go(98);
    expect(within(panel).queryByRole("form", { name: /отказ/i })).toBeNull();
    const second = await declineForm(panel);
    expect(within(second).getByLabelText(PERSON)).toHaveValue("");

    await chooseOption(within(second).getByLabelText("Как клиент сообщил"), "почта");
    fireEvent.change(within(second).getByLabelText(PERSON), { target: { value: SECOND } });
    fireEvent.click(within(second).getByRole("button", { name: "Записать отказ" }));
    await waitFor(() => {
      expect(sent.join("\n")).toContain(SECOND);
    });
    expect(sent.join("\n")).not.toContain(FIRST);
    server.events.removeAllListeners();
  });

  it.each(["rejected", "cancelled"] as const)(
    "у договора в статусе %s кнопки «На подпись» нет",
    async (status) => {
      const found = readProjects().find((p) => p.id === 81);
      if (!found?.contract) throw new Error("fixture");
      writeProject({ ...found, contract: { ...found.contract, status, visas: "none" } });
      signIn("director@demo.example");
      renderAt(PR(81));
      const panel = await card(81);
      await within(panel).findByText("ДОГ-2026/081");
      const contract = panel.querySelector<HTMLElement>(".pf-doc--detail");
      if (!contract) throw new Error("нет блока договора");
      expect(within(contract).queryByRole("button", { name: "На подпись" })).toBeNull();
    },
  );
});
