import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ProjectContractExtraTerms } from "../../../shared/api/generated/model";
import "../../../shared/i18n";
import { ExtraTermsBlock } from "./ExtraTerms";
import { contractStateKey } from "./model";

afterEach(cleanup);

const terms = (over: Partial<ProjectContractExtraTerms>): ProjectContractExtraTerms => ({
  deviation: "none",
  text: "",
  current: "",
  approved: false,
  printed: true,
  allowed: true,
  needed: false,
  deciders: [],
  actions: ["request_deviation"],
  ...over,
});

function show(value: ProjectContractExtraTerms, send = vi.fn()) {
  render(
    <ExtraTermsBlock terms={value} templated={false} busy={false} pending={null} send={send} />,
  );
  return send;
}

describe("Дополнительные условия договора без шаблона", () => {
  it("новый запрос начинается с действующего текста и заменяет его", () => {
    const send = show(terms({ current: "Доставка силами поставщика" }));
    fireEvent.click(screen.getByRole("button", { name: "Изменить условия" }));
    const field = screen.getByLabelText("Условия целиком");
    expect(field).toHaveValue("Доставка силами поставщика");

    fireEvent.change(field, { target: { value: "Оплата 30 дней" } });
    fireEvent.click(screen.getByRole("button", { name: "Отправить «Праву»" }));

    expect(send).toHaveBeenCalledWith("request_deviation", { text: "Оплата 30 дней" });
  });

  it.each([
    [true, true, "Действуют в договоре:"],
    [true, false, "Одобрены «Правом», в договоре не печатаются:"],
    [false, true, "Примечания договора — решения «Права» не было:"],
    [false, false, "Примечания договора — решения «Права» не было, в договоре не печатаются:"],
  ])("действующий текст: одобрен %s, есть место в тексте %s", (approved, printed, caption) => {
    show(terms({ current: "Доставка силами поставщика", approved, printed }));

    expect(screen.getByText("Доставка силами поставщика", { exact: false })).toHaveTextContent(
      `${caption} Доставка силами поставщика`,
    );
  });

  it("об одобренных условиях без места в тексте не сказано, что они печатаются", () => {
    show(
      terms({ deviation: "approved", current: "Оплата 30 дней", approved: true, printed: false }),
    );

    expect(screen.queryByText(/печатаются в договоре\./)).toBeNull();
  });

  it("пока запрос ждёт, названы те, кто решает", () => {
    show(
      terms({
        deviation: "requested",
        text: "Оплата 30 дней",
        deciders: [{ id: 1, name: "Д. Раҳимов" }],
        actions: [],
      }),
    );
    expect(
      screen.getByText(/Дополнительные условия ждут решения «Права»: Д\. Раҳимов\./),
    ).toBeInTheDocument();
  });

  it("после принятой редакции клиента напоминает внести правку, при выключенной настройке называет другой путь", () => {
    show(terms({ needed: true }));
    expect(screen.getByText(/Внесите его правку в текст/)).toBeInTheDocument();
    cleanup();
    show(terms({ needed: true, allowed: false, actions: [] }));
    expect(
      screen.getByText(/отключены\. Правку вносят через КП или реквизиты/),
    ).toBeInTheDocument();
  });

  it("возвращённый проект не называют ещё не отправленным", () => {
    const contract = { status: "project", sent_to_client: false, signing_state: null } as const;
    expect(contractStateKey({ ...contract, returned: true })).toBe("projectReturned");
    expect(contractStateKey(contract)).toBe("project");
  });
});
