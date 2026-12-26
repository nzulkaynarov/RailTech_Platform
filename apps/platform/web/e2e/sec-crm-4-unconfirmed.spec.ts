import { expect, type Page, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SEC-CRM-4: компания, названная набранными данными, показана в «О лиде» как неподтверждённая.
// axe 0, снимки 1512, 1280 и 390 (`E2E_SCREENSHOT_DIR=docs/screens/sec-crm-4`).
const TEXT = "Называет себя контактом компании ООО Ровно-Сервис Демо — не подтверждено";

async function openCard(page: Page): Promise<void> {
  // MSW живёт в service worker — `page.route` его ответы не видит, поэтому подменяем fetch страницы
  await page.addInitScript(`(() => {
    const original = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const request = new Request(input, init);
      const response = await original(request);
      if (request.method !== "GET" || !/\\/crm\\/leads\\/L-\\d+(\\?|$)/.test(request.url)) return response;
      const card = await response.json();
      // заявка с сайта: компанию человек назвал сам, клиента у лида нет
      const patched = {
        ...card,
        channel: "web",
        client: null,
        contacts: { ...card.contacts, company: "Ровно-Сервис", telegram: "dilshod_demo" },
        unconfirmed_company: "ООО Ровно-Сервис Демо",
      };
      return new Response(JSON.stringify(patched), { status: response.status, headers: response.headers });
    };
  })()`);
  await loginAndWait(page, "manager@demo.example");
  await spaGoto(page, "/crm/leads?view=all");
  await page.getByRole("link", { name: "Открыть карточку Дилшод Демо" }).first().click();
  await page.getByRole("tab", { name: "О лиде" }).click();
}

test.describe("SEC-CRM-4: неподтверждённая компания", () => {
  test.skip(({ isMobile }) => isMobile, "десктоп; 390 — отдельный сценарий @mobile");

  for (const [width, height] of [
    [1512, 982],
    [1280, 800],
  ] as const) {
    test(`${String(width)}: строка «Компания», axe 0`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await openCard(page);
      await expect(page.locator("#pf-context-panel").getByText(TEXT)).toBeVisible();
      await settledScreenshot(page, "lead-card");
      await expectNoViolations(page, `карточка ${String(width)}`);
    });
  }
});

test("1280: форма заявки — пометка «не подтверждено» и отметка Telegram снята", async ({
  page,
  isMobile,
}) => {
  test.skip(isMobile, "десктоп");
  await page.setViewportSize({ width: 1280, height: 800 });
  await openCard(page);
  await spaGoto(page, "/crm/leads?lead=L-2046&create=1&panel=open&tab=card");
  const form = page.getByRole("form", { name: "Создать заявку" });
  await form.getByRole("button", { name: /^Контакт/, expanded: false }).click();
  await expect(form.getByText(/это не подтверждено/).last()).toBeVisible();
  const tick = form.getByRole("checkbox", { name: /^Telegram лида/ });
  await expect(tick).not.toBeChecked();
  await tick.check();
  await expect(form.getByText(/станет входом этого человека/)).toBeVisible();
  await settledScreenshot(page, "request-contact");
  await expectNoViolations(page, "форма заявки 1280");
});

test("390: строка «Компания», axe 0", { tag: "@mobile" }, async ({ page, isMobile }) => {
  test.skip(!isMobile, "узкий экран — проект mobile");
  await openCard(page);
  await expect(page.getByRole("dialog").getByText(TEXT)).toBeVisible();
  await settledScreenshot(page, "lead-card");
  await expectNoViolations(page, "карточка 390");
});
