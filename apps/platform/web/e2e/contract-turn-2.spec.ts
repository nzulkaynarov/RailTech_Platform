import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CONTRACT-TURN-2: signed by the company before sending, then the client agreed — no second signing round is offered,
// the header and the contract block say it is the client's scan we wait for.
const WIDTHS = [1512, 1280, 390] as const;

for (const width of WIDTHS) {
  test(`наша подпись стоит: «На подпись» нет, ждём скан клиента, ${String(width)} px`, async ({
    page,
  }) => {
    await page.addInitScript(() => {
      window.localStorage.setItem("rt-pf-mock-signed-before-send", "1");
    });
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);

    await expect(page.getByText("Ждём: скан, подписанный клиентом")).toBeVisible();
    await expect(page.getByText(/наша подпись уже есть\. Ждём подписи клиента/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Внести подписанный оригинал" })).toBeVisible();
    await expect(page.getByRole("button", { name: "На подпись" })).toHaveCount(0);

    const dir = process.env["E2E_SCREENSHOT_DIR"];
    const shot = async (name: string) => {
      if (dir) await page.screenshot({ path: `${dir}/${name}-${String(width)}.png` });
    };
    await shot("card");
    // the page scrolls inside itself, so the buttons get a shot of their own
    await page.getByRole("button", { name: "Отменить договор…" }).scrollIntoViewIfNeeded();
    await shot("actions");
    await expectNoViolations(page, `наша подпись стоит, ${String(width)}`);
  });
}
