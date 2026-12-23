import { type Page, expect, test } from "@playwright/test";

import { login, settledScreenshot } from "./support/app";
import { expectNoViolations } from "./support/axe";

// TG-STAFF-VISIBLE на MSW: «Главная» администратора со строкой «сигнал не доходит», список сотрудников с колонкой
// «Telegram», чипом отбора и «Проверить ещё раз», итог проверки. Снимки 1440 и 390 и axe 0
// (`E2E_SCREENSHOT_DIR=docs/screens/tg-staff-visible`).
const WIDTHS = [1440, 390] as const;
const LINE = "Сигнал о новом запросе с сайта не доходит в Telegram тому, кто должен его получить.";

type State = ["linked"] | ["not_linked"] | ["blocked", "not_started" | "blocked" | "other"];

/** Состояние Telegram демо-сотрудников в хранилище мока (так же, как его пишет сам мок); остальные поля прежние */
async function setTelegram(page: Page, states: Record<string, State>): Promise<void> {
  await page.evaluate(`(async () => {
    const wanted = ${JSON.stringify(states)};
    const response = await fetch("/api/v1/admin/users");
    const body = await response.json();
    const stored = body.items.map(({ roles, ...employee }) => {
      const state = wanted[employee.id];
      const next = { ...employee, role_ids: roles.map((r) => r.id) };
      if (state) {
        delete next.telegram_reason;
        next.telegram = state[0];
        next.telegram_linked = state[0] !== "not_linked";
        if (state[1]) next.telegram_reason = state[1];
      }
      return next;
    });
    window.localStorage.setItem("rt-pf-mock-employees", JSON.stringify(stored));
  })()`);
}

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

test.describe("Telegram сотрудника: что видит администратор", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("«Главная» → «Сотрудники» с отбором → «Проверить ещё раз»", async ({ page }) => {
    await login(page, "admin@demo.example");
    // сигнал не доходит никому: у всех Telegram не привязан или отказывает
    await setTelegram(page, {
      "u-demo-manager": ["blocked", "not_started"],
      "u-demo-director": ["blocked", "blocked"],
      "u-demo-admin": ["not_linked"],
      "u-demo-accountant": ["blocked", "other"],
    });
    await page.goto("/dashboard/queue");
    const line = page.getByRole("note").filter({ hasText: LINE });
    await expect(line).toBeVisible();
    await sized(page, "home-admin", async () => {
      await expect(line).toBeVisible();
    });

    await line.getByRole("link", { name: "Сотрудники" }).click();
    await expect(page).toHaveURL(/telegram=failing/);
    const chip = page.getByRole("button", { name: "Telegram не доходит · 3" });
    await expect(chip).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByText("Демо Снабженцев")).toHaveCount(0);
    await sized(page, "staff-filtered", async () => {
      await expect(page.getByText("Демо Менеджеров").first()).toBeVisible();
    });

    // Путь с «Главной»: проверка в списке с отбором — проверенный остаётся в списке с итогом, число в чипе уменьшается
    await page.setViewportSize({ width: 1440, height: 900 });
    const checked = page.getByRole("row", { name: /Демо Бухгалтеров/ });
    await checked.getByRole("button", { name: "Проверить ещё раз" }).click();
    await expect(checked.getByText(/Сообщение доставлено в \d{2}:\d{2}/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Telegram не доходит · 2" })).toBeVisible();
    await expect(checked.getByText("Привязан", { exact: true })).toBeVisible();
    await expect(checked.getByRole("button", { name: "Проверить ещё раз" })).toHaveCount(0);
    await expectNoViolations(page, "staff-filtered-check 1440");
    await settledScreenshot(page, "staff-filtered-check");

    // часть сотрудников подключена: в списке все три состояния и три причины
    await setTelegram(page, { "u-demo-engineer": ["linked"], "u-demo-all": ["linked"] });
    await page.goto("/admin/org?view=list");
    await expect(page.getByText("Демо Инженеров").first()).toBeVisible();
    await expect(page.getByText("Привязан").first()).toBeVisible();
    await expect(page.getByText("Не привязан").first()).toBeVisible();
    await sized(page, "staff-list", async () => {
      await expect(page.getByText("бот не запущен у сотрудника").first()).toBeVisible();
    });

    // «Проверить ещё раз» у «Не доходит»: строка станет «Привязан», под ней остаётся итог. Итог живёт до ухода со
    // страницы, поэтому на каждой ширине состояние возвращается и список открывается заново.
    const done = page.getByText(/Сообщение доставлено в \d{2}:\d{2}/);
    for (const width of WIDTHS) {
      await setTelegram(page, { "u-demo-accountant": ["blocked", "other"] });
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.goto("/admin/org?view=list");
      const where = page
        .getByRole("row", { name: /Демо Бухгалтеров/ })
        .or(page.getByRole("listitem").filter({ hasText: "Демо Бухгалтеров" }));
      await where.getByRole("button", { name: "Проверить ещё раз" }).click();
      await expect(done).toBeVisible();
      await expect(where.getByText("Привязан", { exact: true })).toBeVisible();
      await expect(where.getByRole("button", { name: "Проверить ещё раз" })).toHaveCount(0);
      await expectNoViolations(page, `staff-check ${String(width)}`);
      await settledScreenshot(page, "staff-check");
    }
  });

  test("карточка сотрудника: состояние, причина и проверка", async ({ page }) => {
    await login(page, "admin@demo.example");
    await setTelegram(page, { "u-demo-accountant": ["blocked", "blocked"] });
    await page.goto("/admin/org/u-demo-accountant");
    await expect(page.getByText("сотрудник остановил бота")).toBeVisible();
    await sized(page, "card", async () => {
      await page.getByRole("button", { name: "Проверить ещё раз" }).scrollIntoViewIfNeeded();
      await expect(page.getByRole("button", { name: "Проверить ещё раз" })).toBeVisible();
    });
  });
});
