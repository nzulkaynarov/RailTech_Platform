import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CONTRACT-TURN-1: the move is ours on a contract that still carries our signature — the project header and the contract
// block say the same, and both ways out are there.
const WIDTHS = [1920, 1512, 1280, 390] as const;

for (const width of WIDTHS) {
  test(`ход за нами: шапка и блок договора говорят одно, ${String(width)} px`, async ({ page }) => {
    await page.addInitScript(() => {
      window.localStorage.setItem("rt-pf-mock-agreed-still-signed", "1");
    });
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);

    await expect(
      page.getByText("Ждём: новую редакцию договора или подписанный оригинал"),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Подготовить новую редакцию" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Внести подписанный оригинал" })).toBeVisible();
    await expect(page.getByText("Принята редакция клиента.", { exact: true })).toBeVisible();
    await expect(page.getByText(/Ждём подписи клиента/)).toHaveCount(0);

    const dir = process.env["E2E_SCREENSHOT_DIR"];
    const shot = async (name: string) => {
      if (dir) await page.screenshot({ path: `${dir}/${name}-${String(width)}.png` });
    };
    await shot("card");
    // the page scrolls inside itself, so the buttons get a shot of their own
    await page.getByRole("button", { name: "Отменить договор…" }).scrollIntoViewIfNeeded();
    await shot("actions");
    await expectNoViolations(page, `ход за нами по договору, ${String(width)}`);
  });
}
