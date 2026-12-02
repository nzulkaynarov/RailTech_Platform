import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOrAddAddressee, pickFiles } from "./support/fields";

// IMP-OWN (ADR-0034): снабженец без возможности «Импорт» проверяет прайс, получает ссылку «Импорт IMP-…», по ней открывается
// карточка, а в «Документы → Импорт» он видит только свой импорт (чужие демо-записи архива не показываются), без кнопки загрузки.
// 1512 и 390.
const PRICE_FILE = {
  name: "werk-nordlicht-price.xlsx",
  mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  buffer: Buffer.from("PK\u0003\u0004 sample price list"),
};

test.describe("Автор видит свои импорты без права на архив", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: проверка прайса даёт ссылку на свой импорт, архив показывает только его`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/erp/catalog?part=import");
      await expect(page.getByRole("heading", { level: 1, name: "Загрузка прайса" })).toBeVisible();
      await chooseOrAddAddressee(page, "Werk Nordlicht GmbH", "Партнёр");
      await pickFiles(page.getByLabel("Файл прайса"), PRICE_FILE);
      await page.getByRole("button", { name: "Проверить" }).click();
      await expect(page.getByText("Проверка: ничего не записано")).toBeVisible();
      const link = page.getByTestId("legacy-import").getByRole("link", { name: /IMP-\d{4}-\d{4}/ });
      await expect(link).toBeVisible();
      await expectNoViolations(page, `ссылка на импорт ${String(width)}`);
      await settledScreenshot(page, `price-own-link-${String(width)}`);

      const number = (await link.textContent())?.replace("Импорт ", "") ?? "";
      await link.click();
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByText(number)).toBeVisible();
      await expect(panel.getByText("Ждёт проверки")).toBeVisible();

      await spaGoto(page, "/eds/imports");
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      await expect(
        page.getByRole("link", { name: new RegExp(`Открыть импорт ${number}`) }),
      ).toBeVisible();
      await expect(page.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ })).toHaveCount(0);
      await expect(page.getByRole("link", { name: /Открыть импорт IMP-\d+-0141/ })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Импорт", exact: true })).toHaveCount(0);
      await expectNoViolations(page, `архив автора ${String(width)}`);
      await settledScreenshot(page, `author-own-archive-${String(width)}`);
    });
  }
});
