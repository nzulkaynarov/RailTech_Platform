import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderUi } from "../../test/renderUi";
import { LegacyImportLink, sourceRefText } from "./LegacyImportLink";

const REGISTERED = { import_id: "6f1b8c1e-2d3a-4f55-9a66-0b7c8d9e1f23", number: "IMP-2026-0144" };

describe("LegacyImportLink (ИМП-1г-2)", () => {
  it("«Импорт IMP-…» — ссылка на строку архива", () => {
    renderUi(<LegacyImportLink registered={REGISTERED} />);
    const link = screen.getByRole("link", { name: "Открыть импорт IMP-2026-0144 в архиве" });
    expect(link).toHaveTextContent("Импорт IMP-2026-0144");
    expect(link.getAttribute("href")).toMatch(
      /^\/eds\/imports\?import=6f1b8c1e-2d3a-4f55-9a66-0b7c8d9e1f23(&panel=open)?$/,
    );
  });

  it("plain — только номер текстом, ссылки нет", () => {
    renderUi(<LegacyImportLink registered={REGISTERED} plain />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByTestId("legacy-import")).toHaveTextContent("Импорт IMP-2026-0144");
  });

  it("регистрации нет (нет права или отказ) — ничего не показывает", () => {
    renderUi(<LegacyImportLink registered={undefined} />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.queryByTestId("legacy-import")).toBeNull();
  });

  it("прежние входы в архиве названы словами, прочие ключи — как есть", () => {
    const t = (key: string) => key;
    expect(sourceRefText("legacy:price", t)).toBe("legacy.price");
    expect(sourceRefText("legacy:request", t)).toBe("legacy.request");
    expect(sourceRefText("mail-17", t)).toBe("mail-17");
    expect(sourceRefText(null, t)).toBeNull();
  });
});
