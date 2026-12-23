import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { leadAction } from "./support/leadActions";

// КАН-4 · КАН-5 (LIST 94, владелец 2026-11-30, доски 134–140): в карточке лида видно, куда клиент просил ответить
// («Куда ответить: почта»), «Запросить номер» просит номер выбранным каналом и ничего не блокирует; лиду только с телефоном
// — «Скопировать ссылку на бота». Снимки 1440 и 390 — `E2E_SCREENSHOT_DIR` (docs/screens/kan45; расхождение выбора и канала — docs/screens/reply-via-truth).

const SIZES = [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
] as const;

function card(page: Page, width: number) {
  return width > 600
    ? page.locator("#pf-context-panel")
    : page.getByRole("dialog", { name: "Карточка лида" });
}

for (const { width, height } of SIZES) {
  test.describe(`Канал ответа в карточке лида, ${String(width)}`, () => {
    test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

    test.beforeEach(async ({ page }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "manager@demo.example");
    });

    test("«Куда ответить» в шапке и «Запросить номер»: просьба уходит, шапка её помнит, действия не блокируются", async ({
      page,
    }) => {
      await spaGoto(page, "/crm/leads?lead=L-2044&panel=open&tab=lead");
      const panel = card(page, width);
      await expect(panel.getByTestId("lead-reply-to")).toHaveText("Куда ответить: почта");
      await settledScreenshot(page, "kan45-reply-to");
      await expectNoViolations(page, "карточка · куда ответить");

      await leadAction(page, panel, "Запросить номер");
      await expect(panel.getByTestId("lead-reply-to")).toContainText("номер запрошен");
      await expect(
        panel.getByRole("button", { name: width > 600 ? /^Закрыть: / : /^Ещё: / }),
      ).toBeEnabled();
      await settledScreenshot(page, "kan45-phone-asked");
      await expectNoViolations(page, "карточка · номер запрошен");
    });

    test("выбрал Telegram, бот не открыт: шапка называет почту и говорит почему, тост — канал из ответа сервера", async ({
      page,
    }) => {
      await spaGoto(page, "/crm/leads?lead=L-2046&panel=open&tab=lead");
      const panel = card(page, width);
      await expect(panel.getByTestId("lead-reply-to")).toHaveText("Куда ответить: почта");
      await expect(panel.getByTestId("lead-reply-note")).toHaveText(
        "Клиент выбрал бота, но ещё не открыл его — отвечаем на почту",
      );
      await settledScreenshot(page, "reply-via-truth-note");
      await expectNoViolations(page, "карточка · выбор и канал разошлись");

      await leadAction(page, panel, "Запросить номер");
      await expect(page.getByText("Просьба о номере ушла письмом")).toBeVisible();
      await settledScreenshot(page, "reply-via-truth-toast");
      await expectNoViolations(page, "карточка · просьба ушла письмом");
    });

    test("лид только с телефоном: «Скопировать ссылку на бота», «Запросить номер» нет у лида с телефоном", async ({
      page,
      context,
    }) => {
      await context.grantPermissions(["clipboard-read", "clipboard-write"]);
      await spaGoto(page, "/crm/leads?lead=L-2077&panel=open&tab=lead");
      const panel = card(page, width);
      // на телефоне оба действия — в «Ещё»: в одном открытом меню и проверка, и нажатие
      if (width > 600) {
        await expect(panel.getByRole("button", { name: "Запросить номер" })).toHaveCount(0);
        await panel.getByRole("button", { name: "Скопировать ссылку на бота" }).click();
      } else {
        await panel.getByRole("button", { name: /^Ещё: / }).click();
        const copy = page.getByRole("menuitem", { name: "Скопировать ссылку на бота" });
        await expect(copy).toBeVisible();
        await expect(page.getByRole("menuitem", { name: "Запросить номер" })).toHaveCount(0);
        await copy.click();
      }
      await expect(page.getByText("Ссылка на бота скопирована")).toBeVisible();
      await settledScreenshot(page, "kan45-bot-link");
      await expectNoViolations(page, "карточка · ссылка на бота");
    });
  });
}
