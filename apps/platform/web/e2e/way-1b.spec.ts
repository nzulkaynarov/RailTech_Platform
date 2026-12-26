import { expect, test } from "@playwright/test";

import { expectNoViolations } from "./support/axe";
import { loginAndWait, settledScreenshot as shot, spaGoto } from "./support/app";

// WAY-1b: шесть тупиков пути сделки (расчёт, «Ждёт резолюции», одобрение КП, договор, счёт, поставка) называют причину,
// кто может (имя и должность) и действие рядом. MSW, 1440 и 390, axe 0; снимки — в E2E_SCREENSHOT_DIR.
const WIDTHS = [1440, 390] as const;
const WHO = /Это могут: .+\./;

test.describe("Тупики пути сделки называют, кто может", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    const size = { width, height: width === 390 ? 844 : 900 };
    const at = String(width);

    test(`расчёт без права зоны: нет кнопки строк, названы люди и кто выдаёт право, ${at} px`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await page.addInitScript("window.localStorage.setItem('rt-pf-mock-calc-bare', '1')");
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}`);
      await expect(page.getByText(/Строк пока нет\. Их добавляет/)).toBeVisible();
      await expect(page.getByRole("button", { name: "Добавить строку" })).toHaveCount(0);
      await expect(page.getByText(/Выдать право может: /)).toBeVisible();
      await expectNoViolations(page, `расчёт ${at}`);
      await shot(page, "calc");
    });

    test(`заявка ждёт резолюции: названо, кто её накладывает, ${at} px`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "universal@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-120")}`);
      await expect(page.getByText("Дарья Директорова")).toBeVisible();
      await expectNoViolations(page, `резолюция ${at}`);
      await shot(page, "resolution");
    });

    test(`КП ждёт решения: «Только просмотр» называет, кто решает, ${at} px`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
      await expect(page.getByTestId("who-can").first()).toContainText(WHO);
      await expectNoViolations(page, `КП ${at}`);
      await shot(page, "quote-approval");
    });

    test(`договор: визировать некому — роль и кто может её назначить, ${at} px`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
      const status = await page.evaluate(() =>
        fetch("/api/v1/eds/projects/111/mock/signing-step", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ visas: "no_holder" }),
        }).then((r) => r.status),
      );
      expect(status).toBe(200);
      await page.waitForTimeout(5_500); // кеш карточки живёт `staleTime` клиента
      await spaGoto(page, "/eds/projects");
      // Ждём список: адрес меняется раньше экрана, и без этого проверки ниже проходили по ещё не убранной карточке, а
      // список подменял её уже во время прокрутки («Element is not attached to the DOM»).
      await expect(page.getByRole("heading", { level: 1, name: "Проекты" })).toBeVisible();
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
      const blocker = page.getByTestId("contract-send-blocker");
      await expect(blocker).toContainText("Визу «Право» поставить некому.");
      await expect(blocker).toContainText(/Назначить может: .+\./);
      await expect(blocker).not.toContainText("администратор");
      await blocker.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `договор ${at}`);
      await shot(page, "contract");
    });

    test(`счёт: панель «Только просмотр» называет, кто подтверждает оплату, ${at} px`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/eds/payments");
      await page.getByRole("link", { name: "Показать счёт СЧ-2026/142 в боковом окне" }).click();
      await expect(page.getByTestId("who-can").first()).toContainText(/Оплату подтверждают: .+\./);
      await expectNoViolations(page, `счёт ${at}`);
      await shot(page, "invoice");
    });

    test(`поставка: отгрузку оформляет другой, названо кто, ${at} px`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, `/erp/stock?view=shipments&request=${encodeURIComponent("ПР-2026-099")}`);
      await expect(page.getByText(/Отгрузку оформляет/)).toBeVisible();
      await expect(page.getByTestId("who-can").first()).toContainText(WHO);
      await expectNoViolations(page, `поставка ${at}`);
      await shot(page, "delivery");
    });
  }
});
