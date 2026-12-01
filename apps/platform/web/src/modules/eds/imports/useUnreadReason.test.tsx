import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useUnreadReason } from "./useUnreadReason";

describe("причина «Не прочитан»: код → текст интерфейса", () => {
  it("известные коды словами, неизвестный код — нейтральный текст, без сырого кода", () => {
    const { result } = renderHook(() => useUnreadReason());
    expect(result.current("file_empty")).toBe("файл пустой");
    expect(result.current("file_too_large")).toBe("файл слишком большой");
    expect(result.current("something_new")).toBe("причина не указана");
    expect(result.current(null)).toBeNull();
  });
});
