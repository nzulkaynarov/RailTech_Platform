import { describe, expect, it } from "vitest";

import { initialsOf } from "./useProductName";

describe("initialsOf", () => {
  it("буквы логотипа из названия компании (задача «Н3»)", () => {
    expect(initialsOf("RailTech (демо)")).toBe("RT");
    expect(initialsOf("ООО Ромашка")).toBe("ОР");
    expect(initialsOf("Платформа")).toBe("ПЛ");
    expect(initialsOf("  ")).toBe("");
    // название продукта — бренд «Ромашка» (не юридическое «ООО «Ромашка»», из-за которого были «ОО»)
    expect(initialsOf("Ромашка")).toBe("РО");
    expect(initialsOf("ООО «Ромашка»")).toBe("ОР");
  });
});
