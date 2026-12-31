import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIGN-DEPUTY-3: подписант, поставивший визу за замещаемого, этот документ не подписывает — видно до нажатия.
// Замещённый подписант подписывает сам. Снимки — `E2E_SCREENSHOT_DIR=docs/screens/sign-deputy-3`.
const ROUTE = "d3a00000-0000-4000-8000-000000000001";
const DIRECTOR = { id: "u-demo-director", name: "Демо Директоров" };
const ACCOUNTANT = { id: "u-demo-accountant", name: "Демо Бухгалтеров" };
const BAR = {
  signer: DIRECTOR,
  visas_for: [ACCOUNTANT],
  own_visa_by: [ACCOUNTANT],
  other_signers: [],
  end_replacement_by: [],
  grant_by: [{ id: 9, name: "Демо Хранителев" }],
};
const CARD = `/eds/projects/${encodeURIComponent("ПР-2026-111")}`;
const SIZES = [
  { width: 1512, height: 982 },
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
  { width: 1920, height: 1080 },
] as const;

async function waitForSignature(page: Page, extra: object) {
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
        who: [DIRECTOR],
        ...extra,
      },
    }),
  );
}

async function check(page: Page, name: string, at: string) {
  await expectNoViolations(page, `${name} ${at}`);
  await settledScreenshot(page, name);
}

test.describe("SIGN-DEPUTY-3", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const size of SIZES) {
    const at = String(size.width);

    test(`the barred signer's card, window and task, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      await waitForSignature(page, { signature_bar: BAR });
      await spaGoto(page, CARD);
      const note = page.getByTestId("signature-bar");
      await expect(note).toContainText("Вы поставили визу за Демо Бухгалтеров");
      await expect(page.getByRole("button", { name: "Подписать" })).toHaveCount(0);
      await check(page, "signer-card", at);

      await page.getByRole("button", { name: "Открыть", exact: true }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByTestId("signature-bar")).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Отказать" })).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Подписать" })).toHaveCount(0);
      await expect(dialog.locator(".ant-skeleton")).toHaveCount(0);
      await check(page, "signer-window", at);

      await spaGoto(page, "/dashboard/queue");
      // список «Задач» уже прочитан при входе: читаем заново
      await page.reload();
      // на телефоне список длиннее окна: смотрим только «Подписать»
      await page.getByRole("button", { name: /^Подписать \d+$/ }).click();
      const row = page.getByText("Договор CT-2026-111: вам подписать нельзя");
      await expect(row).toBeVisible();
      await row.scrollIntoViewIfNeeded();
      await check(page, "signer-queue", at);
    });

    test(`a replaced signer signs himself, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      await waitForSignature(page, {});
      await spaGoto(page, CARD);
      await page.getByRole("button", { name: "Подписать" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByRole("button", { name: "Подписать" })).toBeVisible();
      await expect(dialog.locator(".ant-skeleton")).toHaveCount(0);
      await check(page, "signer-signs", at);
    });
  }
});
