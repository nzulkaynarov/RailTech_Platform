import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto, confirmSend } from "./support/app";

// STAND21-FIX на MSW: «Выставить счёт» с введённым сроком (H1), у отменённого счёта одно слово статуса (H5).
test.describe("Выставить счёт со своим сроком", () => {
  test.skip(({ isMobile }) => isMobile, "десктоп");

  test("введённый срок доходит до карточки, отменённый — одно слово «Отменён»", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1512, height: 900 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-105")}`);
    const docs = page.getByRole("region", { name: "Документы проекта" });
    await docs.getByRole("button", { name: "Выставить счёт…" }).click();
    const form = docs.getByRole("form", { name: "Выставить счёт" });
    await form.getByLabel("Сумма без НДС").fill("500000");
    await form.getByLabel("Назначение").fill("Услуга");
    await form.getByLabel(/Срок оплаты/).fill("5");
    await form.getByRole("button", { name: "Выставить счёт" }).click();
    await confirmSend(page);
    await expect(docs.getByRole("form", { name: "Выставить счёт" })).toHaveCount(0);
    await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
    await shot(page, "invoice-custom-term");

    await docs.getByRole("button", { name: /^Отменить счёт / }).click();
    const cancel = docs.getByRole("form", { name: "Отменить счёт" });
    await cancel.getByLabel("Причина отмены").fill("Выставлен по ошибке");
    await cancel.getByRole("button", { name: "Отменить счёт" }).click();
    const struck = docs.locator("li.pf-doc--cancelled", { hasText: "Выставлен по ошибке" });
    await expect(struck).toBeVisible();
    expect((await struck.innerText()).match(/отменён/gi)).toHaveLength(1);
    await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
    await shot(page, "invoice-cancelled");
  });
});
