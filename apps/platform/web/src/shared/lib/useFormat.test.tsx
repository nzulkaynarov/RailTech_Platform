import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useFormat } from "./useFormat";

/** Пустое — «—», настоящий ноль остаётся «0» (ui-standard §17.8): проверяем обе стороны. */
describe("useFormat: пустое и ноль", () => {
  const fmt = () => renderHook(() => useFormat()).result.current;

  it("positive: ноль, пусто и не число — «—»; число больше нуля — число", () => {
    const f = fmt();
    expect(f.positive(0)).toBe("—");
    expect(f.positive(null)).toBe("—");
    expect(f.positive(undefined)).toBe("—");
    expect(f.positive(3)).toBe("3");
  });

  it("настоящий ноль в суммах, остатках и процентах остаётся «0»", () => {
    const f = fmt();
    expect(f.number(0)).toBe("0");
    expect(f.qty(0)).toBe("0");
    expect(f.money(0)).toMatch(/^0(\D|$)/);
    expect(f.percent(0)).toMatch(/^0(\D|$)/);
  });

  it("orDash и dash: пусто и пробелы — «—», текст как есть", () => {
    const f = fmt();
    expect(f.dash).toBe("—");
    expect(f.orDash(null)).toBe("—");
    expect(f.orDash("  ")).toBe("—");
    expect(f.orDash("Директор")).toBe("Директор");
  });
});
