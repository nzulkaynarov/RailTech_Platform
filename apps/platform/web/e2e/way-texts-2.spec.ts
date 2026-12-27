import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// WAY-TEXTS-2 on MSW: the sandbox says why the bot decided so in words, and a refused action says its own reason.
// axe 0 and screenshots at 1512, 1280 and 390 px.
const WIDTHS = [1512, 1280, 390] as const;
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
      await expect(log.getByText("передача человеку")).toBeVisible();
      await expect(log.getByText("клиент просит человека")).toBeVisible();
      await expect(log.getByText("human_requested")).toHaveCount(0);
      await expectNoViolations(page, `sandbox ${String(width)}`);
      await settledScreenshot(page, `way-texts-2-sandbox-${String(width)}`);
    });

    for (const named of [true, false]) {
      test(`отказ 403 на ${String(width)}: причина, затем кто может (${named ? "who_can" : "без who_can"})`, async ({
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
                  details: { reason: "seller_company_required" },
                  who_can: ${named ? '[{ id: "3", name: "Анна Демова" }]' : "undefined"},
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
        await expect(note).toContainText("у вас нет доступа к этому действию.");
        await expect(note).toContainText(named ? "Анна Демова" : "Возможность выдают:");
        // where the right is given is said only when nobody is named
        await expect(note).not.toContainText("Доступ выдают на странице");
        await expectNoViolations(page, `refusal ${String(width)}`);
        const kind = named ? "refusal" : "refusal-no-who-can";
        await settledScreenshot(page, `way-texts-2-${kind}-${String(width)}`);
      });
    }

    test(`подписчики на ${String(width)}: сбой словами, точный текст по кнопке`, async ({
      page,
    }) => {
      // tall enough for the whole list of the first domain, cards on a phone included
      await page.setViewportSize({ width, height: 1200 });
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/bus");
      const toggle = page.getByRole("button", { name: "Технические подробности" }).first();
      await toggle.scrollIntoViewIfNeeded();
      // the button's text is whole, not cut by the column
      expect(
        await toggle.evaluate((el) => {
          const cell = el.closest("td, li") ?? el;
          return (
            el.getBoundingClientRect().right <= cell.getBoundingClientRect().right &&
            [el, ...el.querySelectorAll("*")].every(
              (node) => node.scrollWidth <= node.clientWidth + 1,
            )
          );
        }),
      ).toBe(true);
      await expect(page.getByText(/подряд · Сбой на стороне получателя/).first()).toBeVisible();
      await settledScreenshot(page, `way-texts-2-subscribers-${String(width)}`);
      await toggle.click();
      await expect(page.locator(".pf-health-pre").first()).toContainText("HTTP");
      // the open block keeps its distance from the action under it (a finger on a phone)
      if (width === 390) {
        const first = page
          .locator(".pf-bus-list > li")
          .filter({ has: page.locator(".pf-health-pre") });
        const tech = await first.locator(".pf-health-tech").boundingBox();
        const retry = await first.getByRole("button", { name: /Повторить все dead/ }).boundingBox();
        expect((retry?.y ?? 0) - ((tech?.y ?? 0) + (tech?.height ?? 0))).toBeGreaterThanOrEqual(8);
        await settledScreenshot(page, `way-texts-2-subscribers-open-${String(width)}`);
      }
      await expectNoViolations(page, `subscribers ${String(width)}`);
    });

    for (const view of ["deliveries", "dlq", "inbox"] as const) {
      test(`${view} на ${String(width)}: фраза об ошибке цела, таблица не шире экрана`, async ({
        page,
      }) => {
        await page.setViewportSize({ width, height: 900 });
        await loginAndWait(page, "admin@demo.example");
        await spaGoto(page, `/admin/bus?view=${view}`);
        const errors = page.locator(".pf-bus-error");
        await expect(errors.first()).toBeVisible();
        if (view === "deliveries") {
          // rt_bus postpones a delivery to a disabled subscriber with these very words in `last_error`
          await expect(
            page.getByText("Отправка отложена: получатель выключен или не настроен").first(),
          ).toBeVisible();
        }
        const cut = await errors.evaluateAll((nodes) =>
          nodes
            .filter((node) => node.scrollHeight > node.clientHeight + 1)
            .map((node) => node.textContent),
        );
        expect(cut).toEqual([]);
        const wider = await page.evaluate(() =>
          [document.documentElement, ...document.querySelectorAll("main, main .pf-fp-scroll")]
            .filter((node) => node.scrollWidth > node.clientWidth + 1)
            .map(
              (node) => `${node.className} ${String(node.scrollWidth)}/${String(node.clientWidth)}`,
            ),
        );
        expect(wider).toEqual([]);
        await settledScreenshot(page, `way-texts-2-${view}-${String(width)}`);
      });
    }
  }
});
