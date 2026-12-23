import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// «Ждём» с длинным списком (свёрнут и раскрыт) и таблица сравнения замечаний к договору (номера пунктов, перенос текста
// в ячейках). Снимки 1440 и 390 px и axe (WCAG 2.1 AA) на MSW.
const WIDTHS = [1440, 390] as const;
const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;

async function viewport(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
}

async function expectNoHorizontalScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate<boolean>(
    "document.documentElement.scrollWidth > document.documentElement.clientWidth",
  );
  expect(overflow, "горизонтальной прокрутки у страницы нет").toBe(false);
}

for (const width of WIDTHS) {
  test(`«Ждём»: двенадцать имён — три и «и ещё 9», список раскрывается, ${String(width)} px`, async ({
    page,
  }) => {
    await viewport(page, width);
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, PR(113));
    const line = page.getByTestId("project-awaiting");
    await expect(line).toContainText("Т. Рахимов, Д. Назаров, А. Каримова");
    await expect(line).not.toContainText("Б. Юлдашев");
    await line.scrollIntoViewIfNeeded();
    await settledScreenshot(page, "awaiting-long");
    await expectNoViolations(page, "ждём: список свёрнут");

    await line.getByRole("button", { name: "и ещё 9" }).click();
    await expect(line).toContainText("Р. Мирзаева");
    await expect(line.getByRole("button", { name: "свернуть" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    await settledScreenshot(page, "awaiting-open");
    await expectNoViolations(page, "ждём: список раскрыт");
    await expectNoHorizontalScroll(page);
  });

  test(`сравнение замечаний: номера пунктов и перенос текста, ${String(width)} px`, async ({
    page,
  }) => {
    await viewport(page, width);
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, PR(114));
    const block = page.getByTestId("contract-remark");
    await expect(block.getByTestId("remark-summary")).toContainText("Изменены п. 2.2, 3");
    await expect(block.getByTestId("remark-summary")).toContainText("Добавлены п. 3.1.2");
    await expect(block.getByTestId("remark-summary")).toContainText("Удалены п. 5");
    // на телефоне пункты — карточками (UI-LAYOUT-3), шире — таблицей
    const table =
      width === 390
        ? block.getByRole("list", { name: "Что изменилось" })
        : block.getByRole("table");
    // повторяющийся пункт 3 (две строки спецификации) и вложенный 3.1.2 названы своими номерами
    const points = table.locator(".pf-remark-point");
    await expect(points.filter({ hasText: /^п\. 3(?![.\d])/ })).toHaveCount(2);
    await expect(points.filter({ hasText: /^п\. 3\.1\.2/ })).toHaveCount(1);
    if (width === 390) {
      // текст пункта переносится в карточке, а не уезжает за край
      const cut = await page.evaluate<number>(
        "[...document.querySelectorAll('.pf-remark-text')].filter((c) => c.getBoundingClientRect().right > innerWidth).length",
      );
      await expect(table.locator(".pf-remark-text").first()).toBeVisible();
      expect(cut, "обе редакции целиком на экране").toBe(0);
    }
    await table.scrollIntoViewIfNeeded();
    await settledScreenshot(page, "remark-diff");
    await expectNoViolations(page, "сравнение замечаний");
    await expectNoHorizontalScroll(page);
  });
}
