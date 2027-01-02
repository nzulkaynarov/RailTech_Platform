import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// СЦ-3 на MSW: письма, не ушедшие, пока почта не была настроена, — список «кому и что», отмеченные отправляются.
// Четыре ширины, axe (WCAG 2.1 AA), снимки — `E2E_SCREENSHOT_DIR=docs/screens/mail-missed-list-1`. Данные вымышленные.
const WIDTHS = [1920, 1512, 1280, 390] as const;
const KEY = "rt-pf-mock-integrations";

for (const width of WIDTHS) {
  test(`@mobile ждавшие письма: список, отметки и отправка · ${String(width)}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/mail");
    // Состояние мока сохраняется после первого действия; затем — пять писем, не ушедших без почты.
    await page.getByRole("button", { name: "Проверить отправку" }).click();
    await expect(page.getByText(/Тестовое письмо/).first()).toBeVisible();
    await page.evaluate(`(() => {
      const state = JSON.parse(window.localStorage.getItem(${JSON.stringify(KEY)}));
      state.smtp.missed = 5;
      window.localStorage.setItem(${JSON.stringify(KEY)}, JSON.stringify(state));
    })()`);
    await page.reload();

    const alert = page
      .getByRole("status")
      .filter({ hasText: "Не ушли, пока почта не была настроена: 5" });
    await expect(alert).toBeVisible();
    await alert.getByRole("button", { name: "Посмотреть" }).click();

    const drawer = page.getByRole("dialog", { name: "Письма ждут отправки" });
    await expect(drawer.getByRole("listitem")).toHaveCount(5);
    await expectNoViolations(page, "письма ждут отправки");
    await settledScreenshot(page, "waiting-letters");

    await drawer.getByRole("checkbox", { name: /Приглашение в кабинет · 2/ }).click();
    await drawer.getByRole("button", { name: "Не отправлять: 3" }).click();
    const confirm = page.getByRole("dialog", { name: "Не отправлять выбранные: 3?" });
    await expect(confirm).toBeVisible();
    await settledScreenshot(page, "waiting-letters-confirm");
    await confirm.getByRole("button", { name: "Отмена" }).click();

    await drawer.getByRole("button", { name: "Отправить: 3" }).click();
    await expect(page.getByText("Отправлено в очередь: 3")).toBeVisible();
    await expect(page.getByText("Не ушли, пока почта не была настроена: 2")).toBeVisible();
  });
}

for (const width of [1512, 390] as const) {
  test(`@mobile ждавшие письма: не всё ушло и пустое окно · ${String(width)}`, async ({ page }) => {
    await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/mail");
    await page.getByRole("button", { name: "Проверить отправку" }).click();
    await expect(page.getByText(/Тестовое письмо/).first()).toBeVisible();
    await page.evaluate(`(() => {
      const state = JSON.parse(window.localStorage.getItem(${JSON.stringify(KEY)}));
      state.smtp.missed = 7;
      window.localStorage.setItem(${JSON.stringify(KEY)}, JSON.stringify(state));
    })()`);
    await page.reload();
    await page.getByRole("button", { name: "Посмотреть" }).click();
    const drawer = page.getByRole("dialog", { name: "Письма ждут отправки" });
    await expect(drawer.getByRole("listitem")).toHaveCount(7);
    await expect(drawer.getByText(/Текст письма не читается/)).toBeVisible();
    await expect(drawer.getByText(/У контакта нет e-mail/)).toBeVisible();
    await expectNoViolations(page, "строки, которые нельзя отправить");
    await settledScreenshot(page, "waiting-letters-unsendable");

    // ERP не приняла одно приглашение: мок этого не умеет, ответ подменяется в странице
    await page.evaluate(`(() => {
      const real = window.fetch;
      window.fetch = async (input, init) => {
        const url = typeof input === "string" ? input : input.url;
        const method = (init && init.method) || input.method || "GET";
        if (method === "POST" && url.endsWith("/admin/integrations/smtp/missed")) {
          const failed = [{ id: 901, to_email: "office@demo-trade.example", reason: "erp_unavailable" }];
          return new Response(JSON.stringify({ queued: 5, failed }), {
            headers: { "Content-Type": "application/json" },
          });
        }
        return real(input, init);
      };
    })()`);
    await drawer.getByRole("button", { name: /^Отправить: \d+$/ }).click();
    await expect(drawer.getByRole("alert")).toContainText("остаются в списке: 1");
    await expectNoViolations(page, "не всё ушло");
    await settledScreenshot(page, "waiting-letters-failed");

    await drawer.getByRole("button", { name: "Отмена" }).click();
    await page.evaluate(`(() => {
      const real = window.fetch;
      window.fetch = async (input, init) => {
        const url = typeof input === "string" ? input : input.url;
        if (url.endsWith("/admin/integrations/smtp/missed")) {
          return new Response(JSON.stringify({ items: [], kinds: [] }), {
            headers: { "Content-Type": "application/json" },
          });
        }
        return real(input, init);
      };
    })()`);
    await page.getByRole("button", { name: "Посмотреть" }).click();
    await expect(drawer.getByText("Всё уже отправлено или убрано из списка")).toBeVisible();
    await expectNoViolations(page, "ждущих писем нет");
    await settledScreenshot(page, "waiting-letters-empty");
  });
}
