import { type Locator, type Page, expect } from "@playwright/test";

/**
 * Наша подпись уже стоит: «Внести подписанный оригинал» просит только скан клиента и дату (OBL-PAPER-FIX).
 * Подписанта не спрашивает, нашу подпись не трогает.
 */
export async function enterClientScan(page: Page, panel: Locator): Promise<void> {
  await panel.getByRole("button", { name: "Внести подписанный оригинал" }).click();
  const dialog = page.getByRole("dialog", { name: "Скан, подписанный клиентом" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("combobox")).toHaveCount(0);
  await dialog.getByLabel("Дата подписания").fill("01.12.2026");
  await dialog.getByLabel("Дата подписания").press("Enter");
  await dialog.locator('input[type="file"]').setInputFiles({
    name: "dogovor-demo.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4\n% demo scan, fictional\n%%EOF\n"),
  });
  await dialog.getByRole("button", { name: "Внести" }).click();
  await expect(dialog).toBeHidden();
}
