import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// «Письмо — это лид»: карточка письма без лишних помощников, карточка лида из письма (тема и «Открыть письмо», основание
// обработки записано само) и шаг «Контакт» заявки без блокировки. Обе ширины, axe. Снимки — по E2E_SCREENSHOT_DIR.
const WIDTHS = [1512, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

async function signInAt(page: Page, email: string, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width < 768 ? 844 : 982 });
  if (page.url().startsWith("http")) {
    await page.evaluate(`window.localStorage.removeItem("rt-pf-mock-session")`);
  }
  await loginAndWait(page, email);
}

test.describe("MAIL-DEAL: письмо и лид из него", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("карточка письма: действия сразу, без «Подсказать» и передачи прайса", async ({ page }) => {
    for (const width of WIDTHS) {
      await signInAt(page, "registrar@demo.example", width);
      await spaGoto(page, "/eds/mail/18");
      await expect(
        page.getByRole("heading", { level: 1, name: "Запрос КП на насосные агрегаты" }),
      ).toBeVisible();
      await expect(page.getByRole("button", { name: "Подсказать", exact: true })).toHaveCount(0);
      await expect(page.getByText("Передать на загрузку прайса")).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Создать лид" })).toBeVisible();
      await shot(page, "mail-card");
      await expectNoViolations(page, `карточка письма ${String(width)}`);
    }
  });

  test("лид из письма: тема и «Открыть письмо», основание записано само, шаг «Контакт» не блокирует", async ({
    page,
  }) => {
    for (const width of WIDTHS) {
      await signInAt(page, "manager@demo.example", width);
      await spaGoto(page, "/crm/leads?lead=L-2091&panel=open&tab=lead");
      await expect(page.getByRole("heading", { name: "Письмо с темой Демо" })).toBeVisible();
      const link = page.getByRole("link", { name: "Открыть письмо" });
      await expect(link.first()).toHaveAttribute("href", "/eds/mail/18");
      await expect(page.getByText(/отмечено сотрудником/)).toBeVisible();
      await expect(page.getByText("нет — отметьте при создании заявки")).toHaveCount(0);
      await shot(page, "lead-card");
      await expectNoViolations(page, `карточка лида ${String(width)}`);

      await spaGoto(page, "/crm/leads?lead=L-2091&create=1&panel=open&tab=lead");
      // Ждём сам мастер: он грузится отдельным куском, до этого на экране прежняя карточка лида с такой же ссылкой. Ссылка
      // мастера лежит в свёрнутом заполненном шаге «Запрос».
      await expect(page.getByRole("heading", { name: "Создать заявку", level: 3 })).toBeVisible();
      await page.getByRole("button", { name: /^Запрос/ }).click();
      await expect(page.getByRole("link", { name: "Открыть письмо" })).toBeVisible();
      await expect(page.getByText("Без основания обработки данных заявку не создать")).toHaveCount(
        0,
      );
      await expect(page.getByRole("checkbox", { name: "Основание получено" })).toHaveCount(0);
      await shot(page, "request-wizard");
      await expectNoViolations(page, `мастер заявки ${String(width)}`);
    }
  });
});
