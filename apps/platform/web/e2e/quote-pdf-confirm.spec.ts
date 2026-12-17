import { type Page, expect, test } from "@playwright/test";

import { confirmSend, loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// QUOTE-PDF-SEND-CONFIRM на MSW, 1440 и 390 px, axe WCAG 2.1 AA:
// — «Открыть PDF» в шапке карточки КП;
// — «Одобрить КП» с каналами и «Отправить повторно» в отчёте открывают окно «Отправить клиенту?»; «Отмена» ничего не шлёт.
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/quote-pdf-confirm), если он задан.
const WIDTHS = [1440, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await waitForMotionEnd(page);
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

const quotePath = (number: string) => `/eds/drafts/${encodeURIComponent(number)}`;

test.describe("КП: PDF для сотрудника и окно отправки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`директор: «Открыть PDF» в шапке; «Одобрить КП» → окно отправки → «Отмена», ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, quotePath("КП-2026/115"));

      await expect(page.getByRole("heading", { level: 1, name: "КП-2026/115" })).toBeVisible();
      const open = page.getByRole("button", { name: "Открыть PDF" });
      await expect(open).toBeVisible();
      await expectNoViolations(page, `шапка КП ${String(width)}`);
      await shot(page, "quote-pdf-header");

      let sent = 0;
      await page.route("**/eds/quotes/*/decision", async (route) => {
        sent += 1;
        await route.continue();
      });
      const form = page.getByRole("form", { name: "Одобрение КП" });
      await form.getByRole("button", { name: "Одобрить КП" }).click();

      const dialog = page.getByRole("dialog");
      await expect(
        dialog.getByText(/Отправить КП-2026\/115 \(версия \d+\) клиенту\?/),
      ).toBeVisible();
      await expect(dialog.getByText("Telegram-бот: чаты компании, Кабинет, Почта")).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Открыть PDF" })).toBeVisible();
      // QUOTE-ITEM-DOCS: документы позиций, видимые клиенту, отмечены; снять отметку можно
      await expect(dialog.getByText("Документы товаров")).toBeVisible();
      await expect(dialog.getByRole("checkbox", { name: /Сертификат соответствия/ })).toBeChecked();
      await expect(dialog.getByRole("checkbox", { name: /Паспорт изделия/ })).toBeChecked();
      await expectNoViolations(page, `окно отправки ${String(width)}`);
      await shot(page, "quote-send-dialog");

      await dialog.getByRole("button", { name: "Отмена" }).click();
      await expect(dialog).toHaveCount(0);
      expect(sent).toBe(0);
    });

    test(`КП без получателя: окно говорит об этом, «Отправить» недоступна, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.addInitScript(() => {
        sessionStorage.setItem("rt.mock.no-recipient", "115");
        const person = { is_primary: false, has_cabinet: false, can_act: false, photo_url: null };
        const shape = {
          id: "1003",
          name: "ООО «Демо-Трейд»",
          people: [
            {
              ...person,
              id: "31",
              name: "Алия Демо",
              position: null,
              has_email: true,
              has_phone: true,
            },
            {
              ...person,
              id: "32",
              name: "Лола Бухгалтерова",
              position: "Бухгалтер",
              has_email: false,
              has_phone: true,
            },
          ],
        };
        localStorage.setItem("rt-pf-mock-card-shape", JSON.stringify(shape));
      });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, quotePath("КП-2026/115"));
      const form = page.getByRole("form", { name: "Одобрение КП" });
      await form.getByRole("button", { name: "Одобрить КП" }).click();

      const dialog = page.getByRole("dialog");
      await expect(dialog.getByText("Получатель не выбран")).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Отправить", exact: true })).toBeDisabled();
      await expectNoViolations(page, `окно без получателя ${String(width)}`);
      await shot(page, "quote-send-no-recipient");

      // Ссылка ведёт в карточку клиента: там контакт отмечается «главным», после возврата получатель есть
      await dialog.getByRole("link", { name: "Отметить главный контакт" }).click();
      const panel =
        width === 390 ? page.getByRole("dialog").last() : page.locator("#pf-context-panel");
      await panel.getByRole("tab", { name: "Обзор" }).click();
      await shot(page, "quote-primary-contact");
      await panel.getByRole("button", { name: "Сделать главным: Алия Демо" }).click();
      await expect(panel.getByText(/главный контакт/)).toBeVisible();
      await page.goBack();
      await page
        .getByRole("form", { name: "Одобрение КП" })
        .getByRole("button", { name: "Одобрить КП" })
        .click();
      const again = page.getByRole("dialog");
      await expect(again.getByText("Алия Демо")).toBeVisible();
      await expect(again.getByRole("button", { name: "Отправить", exact: true })).toBeEnabled();
      await shot(page, "quote-send-after-primary");
    });

    test(`контакт заявки удалён: окно говорит об этом, ссылки «Отметить главный» нет, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.addInitScript(() => {
        sessionStorage.setItem("rt.mock.recipient-archived", "115");
      });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, quotePath("КП-2026/115"));
      await page
        .getByRole("form", { name: "Одобрение КП" })
        .getByRole("button", { name: "Одобрить КП" })
        .click();

      const dialog = page.getByRole("dialog");
      await expect(dialog.getByText("Контакт заявки удалён")).toBeVisible();
      await expect(dialog.getByText("Получатель не выбран")).toHaveCount(0);
      await expect(dialog.getByRole("link", { name: "Отметить главный контакт" })).toHaveCount(0);
      await expect(dialog.getByRole("button", { name: "Отправить", exact: true })).toBeDisabled();
      await expectNoViolations(page, `окно: контакт заявки удалён ${String(width)}`);
      await shot(page, "quote-send-contact-archived");
    });

    test(`менеджер: «Отправить повторно» в отчёте идёт через окно, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, quotePath("КП-2026/113"));

      const report = page.getByRole("list", { name: "Каналы отправки" });
      await report.getByRole("button", { name: "Отправить повторно: Почта" }).click();
      const dialog = page.getByRole("dialog");
      await expect(
        dialog.getByText(/Отправить КП-2026\/113 \(версия \d+\) клиенту\?/),
      ).toBeVisible();
      // у позиций этого КП нет документов для клиента — блока нет, окно как прежде
      await expect(dialog.getByText("Документы товаров")).toHaveCount(0);
      await expectNoViolations(page, `окно повторной отправки ${String(width)}`);
      await shot(page, "quote-resend-dialog");

      await confirmSend(page);
      await expect(
        report.getByText("Почта — передано почтовому сервису, итог ещё не пришёл"),
      ).toBeVisible();
    });
  }
});
