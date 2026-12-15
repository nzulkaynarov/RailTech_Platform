import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { CatalogDocumentKind } from "../../../shared/api/generated/model";
import { renderUi } from "../../../test/renderUi";
import { DocPassportFields } from "./DocPassport";
import { emptyPassport } from "./passportState";

const KINDS: CatalogDocumentKind[] = [
  {
    code: "quality-cert",
    name: "Сертификат качества изготовителя",
    names: { ru: "Сертификат качества изготовителя", uz: "Sifat sertifikati", en: "" },
    has_validity: true,
    client_visible_default: true,
  },
];

describe("Форма документа: вид на языке интерфейса (CATALOG-CARD-STD)", () => {
  it.each([
    ["uz", "Sifat sertifikati"],
    ["en", "Сертификат качества изготовителя"], // перевода нет — русское название
    ["ru", "Сертификат качества изготовителя"],
  ])("язык %s — «%s»", async (language, title) => {
    renderUi(
      <DocPassportFields value={emptyPassport(KINDS)} onChange={() => undefined} kinds={KINDS} />,
      { language },
    );
    fireEvent.mouseDown(screen.getAllByRole("combobox")[0] as HTMLElement);
    await waitFor(() => {
      expect(
        document.querySelector(
          `.ant-select-dropdown:not(.ant-select-dropdown-hidden) [title="${title}"]`,
        ),
      ).not.toBeNull();
    });
  });
});
