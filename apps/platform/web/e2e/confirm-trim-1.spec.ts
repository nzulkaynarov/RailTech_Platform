import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { leadActionHandle } from "./support/leadActions";

// CONFIRM-TRIM: окна подтверждения только у необратимого. Подпись — одно окно подтверждения; виза, резолюция, КП без каналов — без окон (юнит-тесты);
// «Клиент принял» помечает обязательные поля; на телефоне окно уведомления одно.
// Снимки 1440 и 390 — `E2E_SCREENSHOT_DIR=docs/screens/confirm-trim`.
const SIGNING = "d1a00000-0000-4000-8000-000000000001";
const SENT_QUOTE = `/eds/drafts/${encodeURIComponent("КП-2026/113")}`;

async function at(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
}

for (const width of [1440, 390] as const) {
  test.describe(`CONFIRM-TRIM, ${String(width)}`, () => {
    test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

    test("подпись необратима: окно подтверждения остаётся, до него запрос не уходит", async ({
      page,
    }) => {
      await at(page, width);
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/dashboard/queue?signing=${SIGNING}`);
      const dialogs = page.getByRole("dialog");
      await expect(dialogs).toHaveCount(1);
      let posts = 0;
      page.on("request", (r) => {
        if (r.method() === "POST" && r.url().includes("/decision")) posts += 1;
      });
      await dialogs.getByRole("button", { name: "Подписать" }).click();
      await expect(page.getByRole("dialog", { name: /^Подписать .+\?$/ })).toBeVisible();
      await expect(dialogs).toHaveCount(1);
      expect(posts).toBe(0);
      await expectNoViolations(page, `подтверждение подписи ${String(width)}`);
      await settledScreenshot(page, `confirm-trim-sign-${String(width)}`);
      await page.getByRole("dialog").getByRole("button", { name: "Подписать" }).click();
      await expect(page.getByText("Решение сохранено")).toBeVisible();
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
      const mark = (label: string): Promise<string> =>
        page.evaluate<string>(`(() => {
          const dialog = document.querySelector('[role="dialog"]');
          const el = [...(dialog?.querySelectorAll("label") ?? [])].find((l) =>
            (l.textContent ?? "").includes(${JSON.stringify(label)}),
          );
          if (!el) throw new Error("no label");
          return getComputedStyle(el, "::before").content;
        })()`);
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

  async function push(page: Page, title: string): Promise<void> {
    await page.evaluate(
      `window.__rtMockPushNotification?.(${JSON.stringify({ tab: "decisions", needs_action: true, title, subtitle: "Виза" })})`,
    );
  }

  async function ready(page: Page): Promise<void> {
    await expect
      .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
      .toBeGreaterThan(0);
    await expect
      .poll(() =>
        page.evaluate(
          `Object.keys(window.localStorage).some((k) => k.startsWith("rt-pf-notify-seen:"))`,
        ),
      )
      .toBe(true);
    await page.waitForTimeout(300);
  }

  test("A, B, затем C: одно окно, счётчик растёт до «Ещё 3 новых», кнопки карточки доступны", async ({
    page,
  }) => {
    await at(page, 390);
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?lead=L-2044&panel=open&tab=lead");
    const card = page.getByRole("dialog", { name: "Карточка лида" });
    const ask = leadActionHandle(page, card, "Запросить номер");
    await expect(ask).toBeVisible();
    await ready(page);
    const toasts = page.locator(".ant-notification-notice");

    await push(page, "Нужна виза: Договор 1");
    await expect(toasts).toHaveCount(1);
    await push(page, "Нужна виза: Договор 2");
    await expect(page.getByText("Ещё 2 новых")).toBeAttached();
    await page.waitForTimeout(800);
    await expect(toasts).toHaveCount(1);

    // третье событие в пределах окна: счётчик растёт, своего окна нет
    await push(page, "Нужна виза: Договор 3");
    await expect(page.getByText("Ещё 3 новых")).toBeAttached();
    await page.waitForTimeout(800);
    await expect(toasts).toHaveCount(1);
    await expect(page.getByText("Ещё 2 новых")).toHaveCount(0);
    await expect(page.getByText("Нужна виза: Договор 3")).toHaveCount(0);

    // на телефоне поверх открытой карточки всплывающих окон нет (UI-SMALLS-2): кнопки свободны
    await expect(toasts).toBeHidden();
    await ask.click({ trial: true, timeout: 2_000 });
    // карточка закрыта — тот же счётчик на виду
    await page.keyboard.press("Escape");
    await expect(card).toBeHidden();
    await expect(page.getByText("Ещё 3 новых")).toBeVisible();
    await settledScreenshot(page, "confirm-trim-toast-390");
  });
});
