import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// WAY-TEXTS-2 on MSW: the sandbox says why the bot decided so in words, and a refused action says its own reason.
// axe 0 and screenshots at 1440 and 390 px.
const WIDTHS = [1440, 390] as const;
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-105")}`;

async function expectNoViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

test.describe("Метки бота словами", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам тест");

  for (const width of WIDTHS) {
    test(`песочница на ${String(width)}: «Почему так» без кодов`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/crm/kb?view=sandbox");
      await page.getByLabel("Вопрос клиента").fill("Сколько стоит доставка?");
      await page.getByRole("button", { name: "Отправить боту" }).click();
      const log = page.getByRole("log", { name: "Диалог с ботом" });
      await log.getByText("Почему бот ответил так").click();
      await expect(log.getByText("передача менеджеру")).toBeVisible();
      await expect(log.getByText("клиент просит человека")).toBeVisible();
      await expect(log.getByText("human_requested")).toHaveCount(0);
      await expectNoViolations(page, `sandbox ${String(width)}`);
      await settledScreenshot(page, `way-texts-2-sandbox-${String(width)}`);
    });

    test(`отказ 403 на ${String(width)} называет причину из кода и тех, кто может`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      // MSW живёт в service worker — `page.route` его ответы не видит, поэтому подменяем fetch страницы
      await page.addInitScript(`(() => {
        const original = window.fetch.bind(window);
        window.fetch = (input, init) => {
          const url = input instanceof Request ? input.url : String(input);
          const method = (input instanceof Request ? input.method : init && init.method) || "GET";
          return method === "POST" && /\\/eds\\/projects\\/[^/]+\\/signing$/.test(url)
            ? Promise.resolve(new Response(
                JSON.stringify({
                  code: "FORBIDDEN", message: "forbidden", source: "erp",
                  details: { reason: "seller_company_required" }, who_can: [{ id: "3", name: "Анна Демова" }],
                }),
                { status: 403, headers: { "content-type": "application/json" } },
              ))
            : original(input, init);
        };
      })()`);
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, PROJECT);
      await page
        .getByRole("region", { name: "Документы проекта" })
        .getByRole("button", { name: "На подпись" })
        .click();
      const note = page.locator(".ant-message-notice");
      await expect(note).toContainText("Действие доступно сотрудникам компании-продавца.");
      await expect(note).toContainText("Анна Демова");
      await expectNoViolations(page, `refusal ${String(width)}`);
      await settledScreenshot(page, `way-texts-2-refusal-${String(width)}`);
    });
  }
});
