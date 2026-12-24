import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// OUT-C2: об отгрузке и доставке клиенту уходит сообщение — сотрудник видит это до того, как подтвердит: в окне отметки и над
// «Отгрузить» на складе. Снимки 1440 и 390 и axe — `docs/screens/out-c2` (`E2E_SCREENSHOT_DIR`).
const WIDTHS = [1440, 390] as const;

test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

for (const width of WIDTHS) {
  test(`отметка «В пути» называет сообщение клиенту до сохранения (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.addInitScript(() => {
      window.localStorage.setItem("rt-pf-mock-shipment-pending", "1");
    });
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-097")}`);
    await page.getByRole("button", { name: "Отправлено, в пути" }).click();
    const dialog = page.getByRole("dialog", { name: "Отправлено клиенту, в пути" });
    await expect(dialog.getByTestId("client-receives")).toContainText("Клиенту уйдёт");
    await expect(dialog.getByTestId("client-receives")).toContainText("письмо");
    await settledScreenshot(page, "mark-in-transit");
    await expectNoViolations(page, `отметка «в пути», ${String(width)}`);
  });

  test(`«В пути» после «Отгружено» письма не обещает (${String(width)})`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-097")}`);
    await page.getByRole("button", { name: "Отправлено, в пути" }).click();
    const note = page
      .getByRole("dialog", { name: "Отправлено клиенту, в пути" })
      .getByTestId("client-receives");
    await expect(note).toContainText("Изменился статус поставки");
    await expect(note).not.toContainText("письмо");
  });

  test(`склад: над «Отгрузить» — что получит клиент (${String(width)})`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/erp/stock?view=shipments&request=ПР-2026-099");
    const note = page.getByTestId("client-receives");
    await expect(note).toContainText("Когда будет отгружен весь товар");
    await note.scrollIntoViewIfNeeded();
    await settledScreenshot(page, "stock-shipment");
    await expectNoViolations(page, `склад: отгрузка, ${String(width)}`);
  });
}
