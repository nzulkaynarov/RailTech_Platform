import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { QuoteApprovalCard } from "../../../shared/api/generated/model";
import { renderUi } from "../../../test/renderUi";
import { ApprovalReason } from "./QuoteParts";

function quote(over: Record<string, unknown>): QuoteApprovalCard {
  return {
    status: "open",
    totals: { currency: "UZS", subtotal: "100", vat_amount: "12", vat_rate: "12", total: "112" },
    ...over,
  } as unknown as QuoteApprovalCard;
}

describe("LIST 55: одна причина одобрения", () => {
  it("маржа ниже порога: причина с обоими числами", () => {
    renderUi(
      <ApprovalReason
        quote={quote({ internal: { margin_pct: "12.00", min_margin_pct: "15.00" } })}
      />,
    );
    expect(screen.getByTestId("approval-reason")).toHaveTextContent(
      /^Причина: маржа 12 % ниже порога 15 % из резолюции\.$/,
    );
  });

  it("маржа в норме или скрыта: причина — правило «любое КП после виз требует одобрения» и сумма", () => {
    renderUi(
      <ApprovalReason
        quote={quote({ internal: { margin_pct: "20.00", min_margin_pct: "15.00" } })}
      />,
    );
    expect(screen.getByTestId("approval-reason")).toHaveTextContent(
      /^Причина: любое КП после виз требует одобрения\. Сумма с НДС 112/,
    );
  });

  it("решение уже принято: причины нет", () => {
    renderUi(<ApprovalReason quote={quote({ status: "approved" })} />);
    expect(screen.queryByTestId("approval-reason")).toBeNull();
  });
});
