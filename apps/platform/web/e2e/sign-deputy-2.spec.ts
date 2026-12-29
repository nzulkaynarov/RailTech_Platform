import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIGN-DEPUTY-2: подписант замещён, а у заместителя права подписи нет — почему стоит, кто исправит и что сделать.
// Снимки — `E2E_SCREENSHOT_DIR=docs/screens/sign-deputy-2`.
const ROUTE = "d2a00000-0000-4000-8000-000000000001";
const BLOCK = {
  signer: { id: 3, name: "Демо Директоров" },
  deputy: { id: 4, name: "Демо Заместителев" },
  until: "2026-12-31",
  deputy_authorized: false,
  grant_by: [{ id: 9, name: "Демо Хранителев" }],
};

/** Только мок: договор ждёт подписи, а она стоит из-за замещения; окно подписи заведено на вошедшего. */
async function stallTheContract(page: Page) {
  await page.evaluate(
    (body) =>
      fetch("/api/v1/eds/projects/111/mock/signing-step", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body,
      }),
    JSON.stringify({
      visas: "collected",
      number: "CT-2026-111",
      awaiting: {
        waits_for: "sign",
        signing_step: "sign",
        signing_approval_id: ROUTE,
        who: [BLOCK.signer],
        block: BLOCK,
      },
    }),
  );
}

const SIZES = [
  { width: 1512, height: 982 },
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
  { width: 1920, height: 1080 },
] as const;

test.describe("SIGN-DEPUTY-2", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const size of SIZES) {
    const at = String(size.width);

    test(`stalled signature on the card and in the window, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "accountant@demo.example");
      await stallTheContract(page);
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
      const note = page.getByTestId("signing-block");
      await expect(note).toContainText("у заместителя Демо Заместителев нет права подписи");
      await expect(note).toContainText("Демо Хранителев");
      await expect(note).toContainText("Или снять замещение может: Демо Директоров");
      await expectNoViolations(page, `signing-block card ${at}`);
      await settledScreenshot(page, "card");

      await spaGoto(page, `/dashboard/queue?signing=${ROUTE}`);
      await expect(page.getByRole("dialog").getByTestId("signing-block")).toBeVisible();
      await expect(page.getByRole("dialog").getByRole("button", { name: "Подписать" })).toHaveCount(
        0,
      );
      await expectNoViolations(page, `signing-block window ${at}`);
      await settledScreenshot(page, "window");
    });

    test(`a warning when the replacement is set, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/me?part=deputy");
      const who = page.getByTestId("profile-deputy").getByRole("combobox");
      await who.click();
      await who.press("ArrowDown");
      await who.press("Enter");
      const warning = page.getByTestId("replacement-gap");
      await expect(warning).toContainText("нет права подписи");
      await warning.evaluate((node) => {
        node.scrollIntoView({ block: "center" });
      });
      await expectNoViolations(page, `replacement-gap ${at}`);
      await settledScreenshot(page, "replacement-warning");
    });
  }
});
