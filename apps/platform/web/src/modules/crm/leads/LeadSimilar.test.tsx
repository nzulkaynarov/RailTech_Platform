import { screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { readLeads, resetLeads, writeLeads } from "../../../mocks/fixtures/leads";
import { resetMessages } from "../../../mocks/fixtures/messages";
import { panelEl, renderAt, setupBotTests, signIn } from "../../../test/botKit";

setupBotTests();

beforeEach(() => {
  resetLeads();
  resetMessages();
});

/** Лид L-2050 закрыт как «Дубль» лида L-2041 (так его оставляет «Закрыть → Дубль») */
function closeAsDuplicate() {
  const state = readLeads();
  const found = state.leads.find((l) => l.row.lead === "L-2050");
  if (!found) throw new Error("нет лида L-2050");
  found.row.status = "lost";
  found.card.status = "lost";
  found.row.discarded = "duplicate";
  found.card.discarded = "duplicate";
  found.card.duplicate_of = "L-2041";
  writeLeads(state);
}

async function open(lead: string, tab: string) {
  signIn("manager@demo.example");
  const view = renderAt(`/crm/leads?lead=${lead}&panel=open&tab=${tab}`);
  const element = await panelEl();
  await waitFor(() => {
    expect(element.querySelector(".pf-fp-title")).not.toBeNull();
  });
  return { element, ...view };
}

describe("Лид · вкладка «Похожие» (ЛИД-3)", () => {
  it("у лида, закрытого как «Дубль», вкладка есть и ведёт на оригинал", async () => {
    closeAsDuplicate();
    const { element } = await open("L-2050", "similar");
    expect(await within(element).findByRole("heading", { name: "Похожие" })).toBeVisible();
    expect(within(element).getByText("Оригинал: этот лид закрыт как дубль")).toBeVisible();
    const block = element.querySelector<HTMLElement>(".pf-sim");
    if (!block) throw new Error("нет блока «Похоже на»");
    expect(within(block).getByRole("link", { name: "L-2041" })).toHaveAttribute(
      "href",
      "/crm/leads?lead=L-2041&panel=open&tab=dialog",
    );
    expect(within(element).getByRole("tab", { name: "Похожие" })).toBeVisible();
  });

  it("когда показывать нечего, вкладки нет, а адрес ?tab=similar открывает «Переписку»", async () => {
    const { element } = await open("L-2050", "similar");
    expect(within(element).queryByRole("tab", { name: "Похожие" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Похожие" })).toBeNull();
    expect(within(element).getByRole("tab", { name: "Переписка" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });
});
