import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../../test/server";
import { renderUi } from "../../../test/renderUi";
import { RatesView } from "./RefsPanel";

describe("RatesView", () => {
  it("prints a rate in the same form as the rate journal", async () => {
    server.use(
      http.get("*/erp/catalog/exchange-rates", () =>
        HttpResponse.json({
          items: [
            {
              id: "1",
              currency: "USD",
              rate_to_uzs: "13840.2",
              rate_date: "2026-10-26",
              source: "CBU",
            },
          ],
          total: 1,
          page: 1,
          page_size: 50,
        }),
      ),
    );
    renderUi(<RatesView />);
    expect(await screen.findByText(/^13\s840,20$/)).toBeVisible();
    expect(screen.queryByText("13840.2")).toBeNull();
  });
});
