import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CATALOG-INTL-1: цена из колонки с незнакомым названием записывается, и строка говорит, из какой. MSW, без бэкенда.
// Снимки — docs/screens/CATALOG-INTL-1/.

const AWAITING = "c0000000-0000-4000-8000-000000000144";

test.describe("CATALOG-INTL-1: замечание о колонке цены в окне «Импорт»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: проверка называет колонку, из которой взята цена`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, `/eds/imports?review=${AWAITING}`);
      await page.evaluate(async (id) => {
        const send = (url: string, method: string, body: unknown) =>
          fetch(url, {
            method,
            headers: { "content-type": "application/json" },
            body: JSON.stringify(body),
          });
        await send(`/api/v1/erp/imports/${id}/header`, "PUT", {
          supplier_company_id: 5,
          valid_from: null,
          valid_until: null,
        });
        const review = (await (await fetch(`/api/v1/erp/imports/${id}/review`)).json()) as {
          rows: { id: string }[];
        };
        await send(`/api/v1/erp/imports/${id}/rows/${review.rows[0]?.id ?? ""}`, "PATCH", {
          values: { __price_from: "Цена дилерская" },
        });
      }, AWAITING);
      await spaGoto(page, "/erp/catalog");
      await spaGoto(page, `/eds/imports?review=${AWAITING}`);
      const price = page.getByLabel(/^Цена, строка 2/);
      await price.fill("120");
      await price.blur();
      const remark = page.getByText(/цена взята из колонки «Цена дилерская»/).first();
      await expect(remark).toBeVisible();
      await expectNoViolations(page, `замечание ${String(width)}`);
      await remark.scrollIntoViewIfNeeded();
      await settledScreenshot(page, "window-price-column"); // the width is added to the name
    });
  }
});
