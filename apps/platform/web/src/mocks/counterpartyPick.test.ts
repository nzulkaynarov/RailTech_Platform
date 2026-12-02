import { describe, expect, it } from "vitest";

import { isPartnerRow, pickedCompanyById } from "./counterpartyPick";

// PARTNER-PICK: «партнёр» окна «Передан партнёру» — тот же набор, что вкладка «Контрагенты → Партнёры».
describe("isPartnerRow", () => {
  const partnerOf = (id: string): boolean => {
    const row = pickedCompanyById(id);
    if (!row) throw new Error(`нет компании ${id}`);
    return isPartnerRow(row);
  };

  it("поставщик каталога — партнёр", () => {
    expect(partnerOf("16")).toBe(true);
    expect(partnerOf("2")).toBe(true);
  });

  it("клиент, организация-адресат без ролей и кандидат с заявкой — не партнёры", () => {
    expect(partnerOf("7")).toBe(false);
    expect(partnerOf("12")).toBe(false);
    expect(partnerOf("17")).toBe(false);
  });
});
