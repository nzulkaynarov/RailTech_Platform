import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// DM-NUMBERING-3: обмен обозначениями двух видов — номера повторились бы, отказ стоит у обоих полей (MSW).
const WIDTHS = [1512, 1280, 390] as const;

test.describe("DM-NUMBERING-3: обозначение другого вида не даётся", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`обмен обозначениями отклонён у обоих полей на ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/company?tab=numbering");
      const incoming = page.getByLabel("Входящее письмо");
      const outgoing = page.getByLabel("Исходящий номер");
      await expect(incoming).toHaveValue("IN");

      await incoming.fill("OUT");
      await outgoing.fill("IN");
      await page.getByRole("button", { name: "Сохранить нумерацию" }).click();

      await expect(page.getByText("было у вида «Исходящий номер»")).toBeVisible();
      await expect(page.getByText("было у вида «Входящее письмо»")).toBeVisible();
      await expect(incoming).toHaveAttribute("aria-invalid", "true");
      await expect(outgoing).toHaveAttribute("aria-invalid", "true");
      await incoming.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `numbering swap refusal ${String(width)}`);
      await settledScreenshot(page, `refusal-${String(width)}`);
    });
  }
});
