import { QueryClient } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { getGetEdsDocumentPdfQueryKey } from "../../../shared/api/generated/platform-bff";
import { setupEdsTests } from "../../../test/edsKit";
import { server } from "../../../test/server";
import { AppProviders } from "../../../app/providers";
import { LetterPdfPanel } from "./LetterPdfPanel";

setupEdsTests();

const ID = "0b3f6a52-8a52-4c3e-9d1a-5e1f6c7a8b91";
const pdf = {
  status: "pending",
  final: false,
  error: null,
  pages: null,
  requested_at: "2026-11-01T09:00:00Z",
  ready_at: null,
};

describe("LetterPdfPanel", () => {
  it("a panel drawn again keeps asking about the PDF already ordered", async () => {
    let asked = 0;
    server.use(
      http.get("*/eds/documents/:id/pdf", () => {
        asked += 1;
        return HttpResponse.json({ ...pdf, status: "failed", error: "Причина" });
      }),
    );
    const client = new QueryClient();
    client.setQueryData(getGetEdsDocumentPdfQueryKey(ID), pdf);
    // the card has not been read again since the PDF was ordered: it hands over nothing
    render(
      <AppProviders queryClient={client}>
        <LetterPdfPanel documentId={ID} initial={null} canBuild={false} subject="Тема" />
      </AppProviders>,
    );
    expect(await screen.findByText(/Причина/, {}, { timeout: 5_000 })).toBeInTheDocument();
    expect(asked).toBeGreaterThan(0);
  });
});
