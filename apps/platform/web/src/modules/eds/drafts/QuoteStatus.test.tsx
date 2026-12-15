import { cleanup } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { QuoteLifecycle } from "../../../shared/api/generated/model";
import { renderUi } from "../../../test/renderUi";
import { DocumentStatusTag } from "../documents/status";
import { QuoteStatusTag } from "./QuoteStatus";

const WORDS: Record<QuoteLifecycle, string> = {
  sent: "Отправлено клиенту",
  accepted: "Принято клиентом",
  declined: "Отклонено клиентом",
  expired: "Срок истёк",
  closed: "Закрыто с заявкой",
  withdrawn: "Отозвано нами",
};

function text(ui: React.ReactElement): string {
  const { container } = renderUi(ui);
  const value = container.textContent;
  cleanup();
  return value;
}

describe("КП-СТАТУС: шапка карточки и реестр называют КП одним словом", () => {
  it.each(Object.entries(WORDS))("состояние %s: слово «%s» и там и там", (state, word) => {
    const quoteState = state as QuoteLifecycle;
    const header = text(<QuoteStatusTag quote={{ status: "approved", quote_state: quoteState }} />);
    const registry = text(
      <DocumentStatusTag kind="quote" status="approved" quoteState={quoteState} />,
    );
    expect(header).toBe(word);
    expect(registry).toBe(word);
  });

  it("одобрено, но КП ещё не ушло клиенту: «Одобрено» и там и там", () => {
    expect(text(<QuoteStatusTag quote={{ status: "approved", quote_state: null }} />)).toBe(
      "Одобрено",
    );
    expect(text(<DocumentStatusTag kind="quote" status="approved" />)).toBe("Одобрено");
  });

  it("возврат и отказ: слово маршрута и там и там, состояние ERP его не подменяет", () => {
    expect(text(<QuoteStatusTag quote={{ status: "returned", quote_state: "sent" }} />)).toBe(
      text(<DocumentStatusTag kind="quote" status="returned" quoteState="sent" />),
    );
    expect(text(<QuoteStatusTag quote={{ status: "rejected", quote_state: "sent" }} />)).toBe(
      text(<DocumentStatusTag kind="quote" status="rejected" quoteState="sent" />),
    );
  });

  it("версия заменена новой: шапка говорит «Заменена версией N», как и реестр без слова состояния", () => {
    expect(
      text(<QuoteStatusTag quote={{ status: "approved", quote_state: null, superseded_by: 2 }} />),
    ).toBe("Заменена версией 2");
  });
});
