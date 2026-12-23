import { type Page, expect, test } from "@playwright/test";

import { login, settledScreenshot } from "./support/app";
import { expectNoViolations } from "./support/axe";

// TG-STAFF-STEP на MSW: шаг «Привяжите Telegram» первого входа (ожидание и успех), строка на «Главной» тому, кто получает
// запросы с сайта, и отсутствие старого «Подключить уведомления на телефон». Снимки 1440 и 390 и axe 0
// (`E2E_SCREENSHOT_DIR=docs/screens/tg-staff-step`).
const WIDTHS = [1440, 390] as const;
const NOTE =
  "Сигналы о запросах с сайта, за которые отвечаете вы, приходят на почту и в колокольчик.";

async function sized(page: Page, name: string, ready: () => Promise<void>): Promise<void> {
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await ready();
    await expectNoViolations(page, `${name} ${String(width)}`);
    const overflow = await page.evaluate<number>(
      "document.documentElement.scrollWidth - document.documentElement.clientWidth",
    );
    expect(overflow).toBeLessThanOrEqual(0);
    await settledScreenshot(page, name);
  }
}

async function firstLogin(page: Page, email: string): Promise<void> {
  await page.goto("/login");
  await page.evaluate('window.localStorage.setItem("rt-pf-mock-onboarding", "pending")');
  await login(page, email);
}

test.describe("Telegram сотрудника: шаг первого входа и строка на «Главной»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("шаг: ожидание, привязка, проверка связи, «Продолжить»", async ({ page }) => {
    await firstLogin(page, "supply@demo.example"); // Telegram не привязан
    await expect(page.getByRole("heading", { name: "Привяжите Telegram" })).toBeVisible();
    const open = page.getByRole("link", { name: "Открыть бота" });
    await expect(open).toHaveAttribute("href", /t\.me\/rt_demo_bot\?start=staff_/);
    await sized(page, "step-wait", async () => {
      await expect(open).toBeVisible();
    });
    const qr = page.getByRole("img", { name: "QR-код для привязки" });
    await page.setViewportSize({ width: 1440, height: 900 });
    await expect(qr).toBeVisible();
    // на телефоне QR нет
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(qr).toBeHidden();

    // бот подтвердил привязку
    await page.evaluate(
      "window.localStorage.setItem('rt-pf-mock-tg-confirm-u-demo-supply', 'supply_demo')",
    );
    const done = page.getByText(/Связь проверена: сообщение доставлено в \d{2}:\d{2}/);
    await expect(done).toBeVisible({ timeout: 10_000 });
    await sized(page, "step-done", async () => {
      await expect(done).toBeVisible();
    });
    await page.getByRole("button", { name: "Продолжить" }).click();
    await expect(page.getByRole("dialog", { name: /Добро пожаловать/ })).toBeVisible();
  });

  test("«Пропустить»: дальше приветствие, ничего не заблокировано", async ({ page }) => {
    await firstLogin(page, "supply@demo.example");
    await page.getByRole("button", { name: "Пропустить" }).click();
    await expect(page.getByRole("dialog", { name: /Добро пожаловать/ })).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Подключить уведомления на телефон" }),
    ).toHaveCount(0);
  });

  test("«Главная»: строка тому, кто получает запросы с сайта, без Telegram", async ({ page }) => {
    await login(page, "manager@demo.example");
    // отвязываем так же, как «Отвязать» в профиле
    await page.evaluate(`fetch("/api/v1/me/telegram-link", { method: "DELETE" })`);
    await page.reload();
    const note = page.getByRole("note").filter({ hasText: NOTE });
    await expect(note).toBeVisible();
    await expect(note.getByRole("link", { name: "Привязать Telegram" })).toHaveAttribute(
      "href",
      "/me?part=notifications",
    );
    await sized(page, "home-nudge", async () => {
      await expect(note).toBeVisible();
    });
  });
});
