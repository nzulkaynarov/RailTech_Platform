import { type Locator, type Page, expect, test } from "@playwright/test";

import { loginAndWait, partnerCard, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption, chooseOrAddAddressee } from "./support/fields";

// ПАРТНЁР-ЗА-1 на MSW, 1512 и 390 px, axe WCAG 2.1 AA: партнёр ответил письмом, а не в кабинете — снабженец вносит его
// ответ на запрос цены (8 строк: цена, наличие, срок, аналог, «нет предложения»), видит результат и откуда он пришёл;
// в карточке партнёра подтверждает актуальность выбранной цены. Снимки — в E2E_SCREENSHOT_DIR (docs/screens/partner1).
const CALC = "ЗВ-2026-097";
const PARTNER = "ООО «Вымышленная Сталь»";
const STORE = "rt-pf-mock-stock-v1";
const WIDTHS = [1512, 390] as const;
const NAMES = [
  "Рельс Р65",
  "Накладка двухголовая",
  "Болт путевой М22",
  "Гайка М22",
  "Шайба пружинная",
  "Подкладка КБ65",
  "Костыль путевой",
  "Противоугон",
];

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await waitForMotionEnd(page);
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

/** Снимок высокой страницы: боковое окно прокручивается внутри, а кадру нужна вся карточка целиком. */
async function tallShot(page: Page, name: string, card: Locator): Promise<void> {
  const size = page.viewportSize();
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!size || !dir) return;
  if (size.width < 600) {
    // на телефоне карточка — лист со своей прокруткой: снимок самой карточки
    await waitForMotionEnd(page);
    await card.screenshot({ path: `${dir}/${name}-${String(size.width)}.png` });
    return;
  }
  await page.setViewportSize({ width: size.width, height: 2000 });
  await shot(page, name);
  await page.setViewportSize(size);
}

/** Запрос партнёру уходит через форму; в журнале у него 8 строк вместо двух расчётных — как после большой заявки. */
async function sendRequestWithEightLines(page: Page): Promise<void> {
  await spaGoto(page, `/erp/calc/${encodeURIComponent(CALC)}`);
  await page.getByRole("button", { name: "Запросить цену у партнёра" }).click();
  const request = page.getByRole("region", { name: `Запросить цену у партнёра · ${CALC}` });
  await chooseOrAddAddressee(page, PARTNER, "Партнёр");
  await request.getByRole("button", { name: "Отправить запрос" }).click();
  await expect(page.getByText("Запрос ушёл на sales@steel.example")).toBeVisible();
  await page.evaluate(`(() => {
    const names = ${JSON.stringify(NAMES)};
    const state = JSON.parse(window.localStorage.getItem(${JSON.stringify(STORE)}) || "{}");
    const last = state.priceRequests[state.priceRequests.length - 1];
    last.lines = names.map((name, index) => ({
      lineId: 9000 + index,
      name,
      article: "A-" + (index + 1),
      quantity: 10 * (index + 1),
      unit: "шт.",
    }));
    window.localStorage.setItem(${JSON.stringify(STORE)}, JSON.stringify(state));
  })()`);
  await page.reload();
  await expect(
    page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${CALC}` }),
  ).toBeVisible();
}

test.describe("ПАРТНЁР-ЗА-1: ответ партнёра вносит сотрудник", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`ответ на запрос цены и подтверждение цен, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await sendRequestWithEightLines(page);

      const journal = page.getByRole("list", { name: "Запросы цены у партнёров" });
      await expect(journal.getByText("Ждёт ответа")).toBeVisible();
      await journal.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `запрос ждёт ответа ${String(width)}`);
      await shot(page, "1-request-waiting");

      await journal.getByRole("button", { name: `Внести ответ партнёра «${PARTNER}»` }).click();
      const form = page.getByRole("region", { name: `Ответ партнёра · ${PARTNER}` });
      await expect(form.getByRole("textbox", { name: "Цена за ед., строка 8" })).toBeVisible();

      const lines = form.getByRole("list", { name: "Строки ответа" }).getByRole("listitem");
      await chooseOption(form.getByLabel("Валюта"), "USD");
      for (let index = 0; index < NAMES.length; index += 1) {
        const line = lines.nth(index);
        if (index === 6) {
          await line.getByRole("checkbox", { name: "Нет предложения" }).check();
          continue;
        }
        await line
          .getByRole("textbox", { name: `Цена за ед., строка ${String(index + 1)}` })
          .fill(`${String(10 + index)},50`);
        await line.getByLabel("Срок, дн.").fill(String(7 + index));
        if (index % 2 === 0) await chooseOption(line.getByLabel("Наличие"), "В наличии");
        if (index === 3) await line.getByLabel("Аналог").fill("Гайка М22 класс 8");
      }
      await chooseOption(form.getByLabel("Как пришло"), "Письмо");
      await form.getByLabel("От кого").fill("Отдел продаж завода");
      await expectNoViolations(page, `форма ответа ${String(width)}`);
      // все 8 строк в одном кадре: окно задания прокручивается внутри, поэтому на снимок — высокая страница
      const height = page.viewportSize()?.height ?? 982;
      await page.setViewportSize({ width, height: 2300 });
      await form.getByRole("heading", { level: 3 }).scrollIntoViewIfNeeded();
      await shot(page, "2-answer-form-filled");
      await page.setViewportSize({ width, height });

      await form.getByRole("button", { name: "Сохранить ответ" }).click();
      const result = journal.getByRole("list", { name: "Ответ партнёра по строкам" });
      await expect(result.getByText("Нет предложения")).toBeVisible();
      await expect(
        journal.getByText(/Внёс Демо Снабженцев · Письмо · Отдел продаж завода/),
      ).toBeVisible();
      await expect(journal.getByText("Ответ получен")).toBeVisible();
      await journal.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `запрос после ответа ${String(width)}`);
      await shot(page, "3-request-answered");

      await spaGoto(page, "/crm/clients?partner=2&panel=open&tab=card");
      // на телефоне пустое боковое окно «Объект не выбран» ложится поверх карточки — сворачиваем
      const collapse = page.getByRole("button", { name: /Свернуть/ });
      if (await collapse.isVisible().catch(() => false)) await collapse.click();
      const card = partnerCard(page, "АО «Южный Металл»");
      await expect(card.getByRole("button", { name: "Подтвердить актуальность" })).toBeVisible();
      await card
        .getByRole("checkbox", { name: /^Выбрать:/ })
        .first()
        .check();
      await expect(card.getByRole("button", { name: "Подтвердить выбранные (1)" })).toBeVisible();
      await tallShot(page, "4-partner-prices-picked", card);
      await card.getByRole("button", { name: "Подтвердить выбранные (1)" }).click();
      const dialog = page.getByRole("dialog", { name: "Подтвердить актуальность цен" });
      await chooseOption(dialog.getByLabel("Как пришло"), "Звонок");
      await dialog.getByLabel("От кого").fill("Иванов И.");
      await expectNoViolations(page, `подтверждение цен ${String(width)}`);
      await shot(page, "5-confirm-dialog");
      await dialog.getByRole("button", { name: "Подтвердить" }).click();
      await expect(dialog).toBeHidden();
      await expectNoViolations(page, `цены партнёра ${String(width)}`);
      await tallShot(page, "6-partner-prices-confirmed", card);
    });
  }
});
