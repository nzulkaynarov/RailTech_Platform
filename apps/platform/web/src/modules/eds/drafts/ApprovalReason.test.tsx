import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { QuoteApprovalCard } from "../../../shared/api/generated/model";
import { renderUi } from "../../../test/renderUi";
import { ApprovalReason } from "./QuoteParts";

function quote(over: Record<string, unknown>): QuoteApprovalCard {
  return {
    status: "open",
    checklist: [],
    totals: { currency: "UZS", subtotal: "100", vat_amount: "12", vat_rate: "12", total: "112" },
    ...over,
  } as unknown as QuoteApprovalCard;
}

describe("LIST 55: одна причина одобрения", () => {
  it("маржа ниже порога: причина прежняя, число и порог из красной строки чек-листа, без «причины» про маржу", () => {
    renderUi(
      <ApprovalReason
        quote={quote({
          checklist: [{ code: "margin", ok: false, blocking: true, value: "12 % < 15 %" }],
        })}
      />,
    );
    const text = screen.getByTestId("approval-reason").textContent;
    expect(text).toMatch(/^Причина: любое КП после виз требует одобрения\. Сумма с НДС 112/);
    expect(text.match(/Причина/g)).toHaveLength(1);
    expect(screen.getByTestId("approval-margin-closed")).toHaveTextContent(
      "Маржа 12 % < 15 %: одобрение закрыто, пока строка чек-листа красная.",
    );
  });

  it("маржа в норме или скрыта: причина — правило «любое КП после виз требует одобрения» и сумма", () => {
    renderUi(
      <ApprovalReason
        quote={quote({ internal: { margin_pct: "20.00", min_margin_pct: "15.00" } })}
      />,
    );
    expect(screen.queryByTestId("approval-margin-closed")).toBeNull();
    expect(screen.getByTestId("approval-reason")).toHaveTextContent(
      /^Причина: любое КП после виз требует одобрения\. Сумма с НДС 112/,
    );
  });

  it("решение уже принято: причины нет", () => {
    renderUi(<ApprovalReason quote={quote({ status: "approved" })} />);
    expect(screen.queryByTestId("approval-reason")).toBeNull();
  });
});
