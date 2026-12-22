import { type Page, expect, test } from "@playwright/test";

import {
  confirmSend,
  loginAndWait,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
} from "./support/app";
import { expectNoViolations } from "./support/axe";

// OUT-B-2: находки приёмки 69 по окну «Отправка» — получил ли клиент счёт, «Выставить счёт…» с карточки проекта, документ
// изменился под открытым окном, заголовок без получателей, кто выставляет. MSW, 1440 и 390 px, axe WCAG 2.1 AA.
const WIDTHS = [1440, 390] as const;

async function check(page: Page, name: string, width: number): Promise<void> {
  await waitForMotionEnd(page);
  await expectNoViolations(page, `${name}, ${String(width)}`);
  await settledScreenshot(page, name);
}

test.describe("OUT-B-2: окно «Отправка»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test.describe(`${String(width)} px`, () => {
      test.use({ viewport: { width, height: width === 390 ? 844 : 900 } });

      test("счёт: не виден клиенту → отправлен и когда", async ({ page }) => {
        await loginAndWait(page, "accountant@demo.example");
        await spaGoto(page, "/eds/payments");
        await page.getByRole("link", { name: "Показать счёт СЧ-2026/142 в боковом окне" }).click();
        await expect(page.getByText("Клиент этот счёт ещё не видит.")).toBeVisible();
        await check(page, "sheet-not-sent", width);
        await page.getByRole("button", { name: "Отправить клиенту" }).click();
        await expect(page.getByRole("dialog").getByText("Азамат Тестов")).toBeVisible();
        await confirmSend(page);
        await expect(page.getByText(/^Отправлен клиенту \d\d\.\d\d\.\d{4}\.$/)).toBeVisible();
        await expect(page.getByRole("button", { name: "Отправить повторно" })).toBeVisible();
        await check(page, "sheet-sent", width);
      });

      test("проект: «Выставить счёт…» говорит, что клиент не видит, и открывает окно", async ({
        page,
      }) => {
        await loginAndWait(page, "accountant@demo.example");
        await spaGoto(page, "/eds/projects/ПР-2026-097");
        const panel = page.getByRole("region", { name: "Документы проекта" });
        await panel.getByRole("button", { name: "Выставить счёт…" }).click();
        const form = panel.getByRole("form", { name: "Выставить счёт" });
        await form.getByLabel("Сумма без НДС").fill("1000");
        await form.getByLabel("Назначение").fill("Предоплата");
        await form.getByRole("button", { name: "Выставить счёт" }).click();
        await expect(page.getByText("Счёт выставлен. Клиент его ещё не видит.")).toBeVisible();
        await expect(panel.getByText(/Клиент этот счёт ещё не видит\./)).toBeVisible();
        await panel.getByText(/Клиент этот счёт ещё не видит\./).scrollIntoViewIfNeeded();
        await check(page, "project-invoice-not-sent", width);
        await page
          .locator(".ant-notification-notice")
          .getByRole("button", { name: "Отправить клиенту" })
          .click();
        await expect(page.getByRole("dialog").getByText("Азамат Тестов")).toBeVisible();
      });

      test("договор отменили под открытым окном: «Документ изменился»", async ({ page }) => {
        await loginAndWait(page, "accountant@demo.example");
        await spaGoto(page, "/eds/projects/ПР-2026-111");
        const panel = page.getByRole("region", { name: "Документы проекта" });
        await panel.getByRole("button", { name: "На согласование клиенту" }).click();
        await expect(page.getByRole("dialog").getByText("Азамат Тестов")).toBeVisible();
        // «другая вкладка»: договор отменяют, пока окно открыто
        const status = await page.evaluate(async () => {
          const response = await fetch(
            `/api/v1/eds/projects/${encodeURIComponent("ПР-2026-111")}/contract`,
            {
              method: "POST",
              headers: { "content-type": "application/json" },
              body: JSON.stringify({ action: "withdraw", reason: "Тестовая отмена" }),
            },
          );
          return response.status;
        });
        expect(status).toBe(200);
        await confirmSend(page);
        const changed = page.getByRole("dialog", { name: "Документ изменился" });
        await expect(changed.getByText("Договор отменён.")).toBeVisible();
        await expect(changed.getByRole("button", { name: "Открыть заново" })).toHaveCount(0);
        await check(page, "window-changed", width);
      });

      test("отправлять некому: окно называется «Выставить счёт?»", async ({ page }) => {
        await loginAndWait(page, "accountant@demo.example");
        await page.evaluate(`window.localStorage.setItem("rt-pf-mock-outbox-nobody", "on")`);
        await spaGoto(page, "/eds/payments?show=to_issue");
        await page.getByRole("link", { name: "Показать счёт СЧ-2026/143 в боковом окне" }).click();
        await page
          .getByRole("form", { name: "Выставить счёт" })
          .getByRole("button", { name: "Выставить счёт" })
          .click();
        const dialog = page.getByRole("dialog", { name: "Выставить счёт?" });
        await expect(dialog.getByRole("button", { name: "Только выставить" })).toBeVisible();
        await check(page, "window-nobody", width);
      });

      test("директор: черновик — названо, кто выставляет", async ({ page }) => {
        await loginAndWait(page, "director@demo.example");
        await spaGoto(page, "/eds/payments?show=to_issue");
        await page.getByRole("link", { name: "Показать счёт СЧ-2026/143 в боковом окне" }).click();
        await expect(page.getByTestId("who-can")).toBeVisible();
        await check(page, "sheet-who-can", width);
      });
    });
  }
});
