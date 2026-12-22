import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIG-2 «Настройки → Шаблоны → Подпись» (решение владельца 2026-12-21, доски 182–186): два набора галочками, правило
// «кому какой набор», живой просмотр; axe 0 и снимки 1440 и 390 (`E2E_SCREENSHOT_DIR=docs/screens/sig-2`).
const WIDTHS = [1440, 390] as const;

for (const width of WIDTHS) {
  test(`подпись письма: страница, набор и просмотр, ${String(width)} px`, async ({ page }) => {
    test.setTimeout(90_000);
    await page.setViewportSize({ width, height: width === 1440 ? 1180 : 844 });
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/templates?tab=signature");
    await expect(page.getByRole("heading", { level: 1, name: "Шаблоны" })).toBeVisible();
    await expect(page.getByRole("tab", { name: "Подпись" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    const direct = page.getByRole("group", { name: /^Прямой контакт/ });
    await expect(direct.getByRole("checkbox", { name: /Кабинет клиента/ })).toBeChecked();
    await expect(page.getByText("Остальные письма")).toBeVisible();
    await expect(page.getByRole("button", { name: "Удалить строку" })).toHaveCount(3);
    expect(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")).toBe(
      true,
    );
    await expectNoViolations(page, `signature ${String(width)}`);
    await settledScreenshot(page, "signature");
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    if (dir) {
      // экран прокручивается внутри окна: правило и просмотр — отдельными снимками
      await page
        .getByRole("region", { name: "Кому какой набор" })
        .screenshot({ path: `${dir}/signature-rules-${String(width)}.png` });
      await page
        .getByRole("complementary", { name: "Как увидит получатель" })
        .screenshot({ path: `${dir}/signature-preview-${String(width)}.png` });
    }

    // личные контакты в «Лице компании» недоступны
    const face = page.getByRole("group", { name: /^Лицо компании/ });
    await expect(face.getByRole("checkbox", { name: /Почта сотрудника/ })).toBeDisabled();
  });
}

for (const width of WIDTHS) {
  test(`подпись письма без права «Настройки»: только просмотр, axe, ${String(width)} px`, async ({
    page,
  }) => {
    test.setTimeout(90_000);
    await page.setViewportSize({ width, height: width === 1440 ? 1180 : 844 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, "/admin/templates?tab=signature");
    const face = page.getByRole("group", { name: /^Лицо компании/ });
    await expect(face.getByRole("checkbox", { name: /^Имя/ })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Сохранить" })).toHaveCount(0);
    await expectNoViolations(page, `signature read-only ${String(width)}`);
    await settledScreenshot(page, "signature-readonly");
  });
}
