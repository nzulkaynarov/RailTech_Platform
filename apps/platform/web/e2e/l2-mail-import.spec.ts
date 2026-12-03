import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// L2 на MSW: делопроизводитель открывает письмо во «Входящей почте» и нажимает «Импорт» — письмо с вложениями уходит в
// единый импорт действием сотрудника; в карточке появляются номер импорта и «Открыть проверку», письмо «в работе». Обе
// ширины, axe (WCAG 2.1 AA), снимки в docs/screens/l2mail/. Данные вымышленные.
const WIDTHS = [1512, 390] as const;
const REGISTRAR = "registrar@demo.example";
const KEYS = ["rt-pf-mock-session", "rt-pf-mock-inbound-mail"];

async function settledShot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(500);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

async function expectFits(page: Page, context: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - document.documentElement.clientWidth",
  );
  expect(overflow, context).toBeLessThanOrEqual(0);
}

for (const width of WIDTHS) {
  test(`@mobile «Импорт» у письма: номер и «Открыть проверку» · ${String(width)}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
    if (page.url().startsWith("http")) {
      await page.evaluate(KEYS.map((key) => `window.localStorage.removeItem("${key}");`).join(" "));
    }
    await loginAndWait(page, REGISTRAR);
    await spaGoto(page, "/eds/mail/18");
    await expect(
      page.getByRole("heading", { level: 1, name: "Запрос КП на насосные агрегаты" }),
    ).toBeVisible();

    const block = page.getByRole("region", { name: "Импорт" });
    await expect(block).toBeVisible();
    await expect(block.getByRole("button", { name: "Импорт" })).toBeVisible();
    await expectNoViolations(page, "письмо до импорта");
    await expectFits(page, "письмо до импорта");
    await settledShot(page, "mail-import-before");

    await block.getByRole("button", { name: "Импорт" }).click();
    await expect(block.getByText("Письмо в импорте IMP-2026-0042.")).toBeVisible();
    await expect(block.getByRole("link", { name: "Открыть проверку" })).toHaveAttribute(
      "href",
      /\/eds\/imports\?review=3f6c9b2e-41a7-4d85-9e0b-7c2a5d8f1b64$/,
    );
    await expect(block.getByRole("button", { name: "Импорт" })).toHaveCount(0);
    await expectNoViolations(page, "письмо после импорта");
    await expectFits(page, "письмо после импорта");
    await settledShot(page, "mail-import-after");
  });
}
