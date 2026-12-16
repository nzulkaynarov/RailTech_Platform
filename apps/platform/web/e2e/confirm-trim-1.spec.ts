import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CONFIRM-TRIM: окна подтверждения только у необратимого. Подпись — одно окно и один клик, без вопроса поверх;
// «Клиент принял» помечает обязательные поля; на телефоне окно уведомления одно; кнопки «Нового лида» внизу листа.
// Снимки 1440 и 390 — `E2E_SCREENSHOT_DIR=docs/screens/confirm-trim`.
const SIGNING = "d1a00000-0000-4000-8000-000000000001";
const SENT_QUOTE = `/eds/drafts/${encodeURIComponent("КП-2026/113")}`;

async function at(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
}

for (const width of [1440, 390] as const) {
  test.describe(`CONFIRM-TRIM, ${String(width)}`, () => {
    test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

    test("подпись: одно окно и один клик, второго вопроса нет", async ({ page }) => {
      await at(page, width);
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/dashboard/queue?signing=${SIGNING}`);
      const dialogs = page.getByRole("dialog");
      await expect(dialogs).toHaveCount(1);
      await expectNoViolations(page, `окно подписи ${String(width)}`);
      await settledScreenshot(page, `confirm-trim-sign-${String(width)}`);
      let posts = 0;
      page.on("request", (r) => {
        if (r.method() === "POST" && r.url().includes("/decision")) posts += 1;
      });
      await dialogs.getByRole("button", { name: "Подписать" }).click();
      await expect(page.getByText("Решение сохранено")).toBeVisible();
      await expect(page.getByRole("dialog")).toHaveCount(0);
      expect(posts).toBe(1);
    });

    test("«Клиент принял»: обязательные поля помечены звёздочкой, необязательный файл — нет", async ({
      page,
    }) => {
      await at(page, width);
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, SENT_QUOTE);
      await page.getByRole("button", { name: "Клиент принял" }).click();
      const dialog = page.getByRole("dialog", { name: "Клиент принял КП" });
      await expect(dialog).toBeVisible();
      const mark = (label: string) =>
        dialog
          .locator("label", { hasText: label })
          .first()
          .evaluate((el) => getComputedStyle(el, "::after").content);
      for (const label of [
        "Как клиент сообщил",
        "Кто со стороны клиента",
        "Когда",
        "Что ответил клиент",
      ]) {
        expect(await mark(label), label).toContain("*");
      }
      expect(await mark("Подтверждение клиента")).not.toContain("*");
      await expectNoViolations(page, `«Клиент принял» ${String(width)}`);
      await settledScreenshot(page, `confirm-trim-client-decision-${String(width)}`);
    });
  });
}

test.describe("CONFIRM-TRIM, телефон", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("два новых события — одно окно «Ещё N новых», а не два окна на треть экрана", async ({
    page,
  }) => {
    await at(page, 390);
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/");
    await expect
      .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
      .toBeGreaterThan(0);
    await page.waitForTimeout(500);
    for (const title of ["Нужна виза: Договор 1", "Нужна виза: Договор 2"]) {
      await page.evaluate(
        `window.__rtMockPushNotification?.(${JSON.stringify({ tab: "decisions", needs_action: true, title, subtitle: "Виза" })})`,
      );
    }
    await expect(page.locator(".ant-notification-notice").first()).toBeVisible();
    await page.waitForTimeout(600);
    await expect(page.locator(".ant-notification-notice")).toHaveCount(1);
    await settledScreenshot(page, "confirm-trim-toast-390");
  });

  test("«Новый лид»: кнопки внизу листа, под ними нет пустой полосы", async ({ page }) => {
    await at(page, 390);
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?new=1");
    const form = page.getByRole("form", { name: "Новый лид" });
    await expect(form).toBeVisible();
    const create = form.getByRole("button", { name: "Создать лид" });
    await expect
      .poll(async () => {
        const box = await create.boundingBox();
        return box ? 844 - (box.y + box.height) : 999;
      })
      .toBeLessThan(40);
    await expectNoViolations(page, "новый лид 390");
    await settledScreenshot(page, "confirm-trim-new-lead-390");
  });
});
