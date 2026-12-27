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

async function openRequest(page: Page): Promise<void> {
  await openCard(page);
  await spaGoto(page, "/crm/leads?lead=L-2046&create=1&panel=open&tab=card");
}

/** Шаг «Контакт» с отметкой мессенджера и состояние «Осталось» с выключенной «Создать заявку». */
async function checkRequest(page: Page, width: number): Promise<void> {
  await openRequest(page);
  const form = page.getByRole("form", { name: "Создать заявку" });
  await form.getByRole("button", { name: /^Контакт/, expanded: false }).click();
  await expect(form.getByText(/это не подтверждено/).last()).toBeVisible();
  const tick = form.getByRole("checkbox", { name: /^Telegram лида/ });
  await expect(tick).not.toBeChecked();
  await expect(
    form.getByText(/уведомления, вход в кабинет из мессенджера лида и документы компании/),
  ).toBeVisible();
  await tick.scrollIntoViewIfNeeded();
  await settledScreenshot(page, "request-contact");
  await expectNoViolations(page, `форма заявки ${String(width)}`);
  // выключенная «Создать заявку» с причиной — на шаге «Проверка и отправка»
  await form.getByRole("button", { name: /^Проверка и отправка/, expanded: false }).click();
  const submit = form.getByRole("button", { name: /Создать заявку/ });
  await expect(submit).toBeDisabled();
  await expect(form.getByText(/Осталось/).first()).toBeVisible();
  await submit.scrollIntoViewIfNeeded();
  await settledScreenshot(page, "request-remaining");
}

for (const [width, height] of [
  [1512, 982],
  [1280, 800],
] as const) {
  test(`${String(width)}: форма заявки — «Контакт» и «Осталось»`, async ({ page, isMobile }) => {
    test.skip(isMobile, "десктоп");
    await page.setViewportSize({ width, height });
    await checkRequest(page, width);
  });
}

test(
  "390: форма заявки — «Контакт» и «Осталось»",
  { tag: "@mobile" },
  async ({ page, isMobile }) => {
    test.skip(!isMobile, "узкий экран — проект mobile");
    await checkRequest(page, 390);
  },
);

test("390: строка «Компания», axe 0", { tag: "@mobile" }, async ({ page, isMobile }) => {
  test.skip(!isMobile, "узкий экран — проект mobile");
  await openCard(page);
  await expect(page.getByRole("dialog").getByText(TEXT)).toBeVisible();
  await settledScreenshot(page, "lead-card");
  await expectNoViolations(page, "карточка 390");
});
