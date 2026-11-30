import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { chooseOrAddAddressee, fillDate } from "./support/fields";
import { loginAndWait, reveal, spaGoto, waitForMotionEnd } from "./support/app";

// EDS-DUP «Одно письмо — один входящий номер» на MSW: форма «Зарегистрировать входящее» в фоне находит то же письмо
// (корреспондент + исх. № + дата) и похожие; «Это другое письмо — зарегистрировать» просит причину; в карточке ВХ —
// «Это дубль ВХ-…» с «Что произойдёт», после — статус «Дубль» и ссылка на оригинал. Обе ширины, axe.
const WIDTHS = [1512, 390] as const;
const REGISTRAR = "registrar@demo.example";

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

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

async function expectFits(page: Page, context: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - document.documentElement.clientWidth",
  );
  expect(overflow, context).toBeLessThanOrEqual(0);
}

async function signInAt(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width < 768 ? 844 : 982 });
  if (page.url().startsWith("http")) {
    await page.evaluate(`window.localStorage.removeItem("rt-pf-mock-session")`);
  }
  await loginAndWait(page, REGISTRAR);
}

test.describe("EDS-DUP: одно письмо — один входящий номер", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("форма находит то же письмо и похожие; «Это другое письмо» — с причиной", async ({
    page,
  }) => {
    for (const width of WIDTHS) {
      await signInAt(page, width);
      await spaGoto(page, "/eds/register");
      await expect(
        page.getByRole("heading", { level: 1, name: "Регистрация входящего документа" }),
      ).toBeVisible();
      await reveal(page.getByLabel("Корреспондент (организация)", { exact: true }));
      await chooseOrAddAddressee(page, 'акб "Демо-Банк"', "Корреспондент (организация)");
      await (await reveal(page.getByLabel("Исходящий номер отправителя"))).fill("№ 12-07/881");
      await fillDate(page.getByLabel("Дата у отправителя"), "2026-10-18");

      const exact = page
        .getByRole("alert")
        .filter({ hasText: "Похоже, это письмо уже зарегистрировано" });
      await expect(exact).toBeVisible();
      await expect(exact.getByRole("link", { name: "ВХ-100/26" })).toBeVisible();
      await expect(exact.getByText("Принято к сведению")).toBeVisible();
      await exact.scrollIntoViewIfNeeded();
      await shot(page, "register-exact");
      await expectFits(page, `форма ${String(width)}`);
      await expectNoViolations(page, `то же письмо ${String(width)}`);

      await exact.getByRole("button", { name: "Это другое письмо — зарегистрировать" }).click();
      await expect(page.getByLabel("Почему это другое письмо")).toBeVisible();
      await (
        await reveal(page.getByLabel("Почему это другое письмо"))
      ).fill("Повторное письмо с исправленной суммой");
      await shot(page, "register-force");
      await expectNoViolations(page, `причина ${String(width)}`);

      await fillDate(page.getByLabel("Дата у отправителя"), "2026-10-19");
      const similar = page.getByRole("status").filter({ hasText: "Похожие письма" });
      await expect(similar).toBeVisible();
      await expect(similar.getByText(/тот же исх\. №/)).toBeVisible();
      await expect(exact).toHaveCount(0);
      await similar.scrollIntoViewIfNeeded();
      await shot(page, "register-similar");
      await expectNoViolations(page, `похожие ${String(width)}`);
    }
  });

  // ПОХ-1: блок «Похоже на» на карточке входящего. Нажатия считает сам сценарий (`clicks`): из блока — два (строка блока,
  // «Отметить дублем»), через поиск — три («Найти другое письмо», выбрать письмо, «Отметить дублем»); номер никто не набирает.
  // Одного нажатия нет: дубль необратим, «Отметить дублем» в окне — подтверждение (одно нажатие придёт с отменой, ПОХ-2).
  test("«Похоже на»: дубль через окно и письмо через поиск", async ({ page }) => {
    for (const width of WIDTHS) {
      const open = async () => {
        await signInAt(page, width);
        await spaGoto(page, `/eds/inbox/${encodeURIComponent("ВХ-99/26")}`);
        await expect(
          page.getByRole("heading", { level: 1, name: "Письмо ВХ-99/26" }),
        ).toBeVisible();
        const block = page.locator(".pf-sim");
        await expect(block.getByRole("link", { name: "ВХ-98/26" })).toBeVisible();
        return block;
      };

      let block = await open();
      await expect(block.getByText("Тот же отправитель и тема")).toBeVisible();
      // одна точка входа: отдельной кнопки «Это дубль» при блоке нет
      await expect(page.getByRole("button", { name: "Это дубль", exact: true })).toHaveCount(0);
      await block.scrollIntoViewIfNeeded();
      await shot(page, "card-similar");
      await expectFits(page, `блок ${String(width)}`);
      await expectNoViolations(page, `блок «Похоже на» ${String(width)}`);

      let clicks = 0;
      await block.getByRole("button", { name: "Найти другое письмо" }).click();
      clicks += 1;
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByRole("radio", { name: /ВХ-98\/26/ })).not.toBeChecked();
      await dialog
        .getByRole("searchbox", { name: "Какое письмо оригинал" })
        .fill("запрос коммерческого");
      const found = dialog.getByRole("radio", { name: /ВХ-98\/26/ });
      await expect(found).toBeVisible();
      await expect(dialog.getByText("похоже", { exact: true })).toHaveCount(0);
      await found.check();
      clicks += 1;
      await dialog.getByLabel("Комментарий").fill("Пришло дважды: почтой и курьером");
      await shot(page, "dialog-search");
      await expectFits(page, `окно ${String(width)}`);
      await expectNoViolations(page, `окно поиска ${String(width)}`);
      await dialog.getByRole("button", { name: "Отметить дублем" }).click();
      clicks += 1;
      await expect(dialog).toHaveCount(0);
      const banner = page.getByRole("status").filter({ hasText: "Дубль письма" });
      await expect(banner.getByRole("link", { name: "ВХ-98/26" })).toBeVisible();
      console.log(`ПОХ-1 ${String(width)}: через поиск — ${String(clicks)} нажатия`);
      expect(clicks).toBe(3);

      block = await open();
      clicks = 0;
      await block.getByRole("button", { name: "Это дубль ВХ-98/26" }).click();
      clicks += 1;
      await expect(page.getByRole("status").filter({ hasText: "Дубль письма" })).toHaveCount(0);
      await expect(dialog.getByRole("radio", { name: /ВХ-98\/26/ })).toBeChecked();
      await expect(dialog.getByText("похоже", { exact: true })).toBeVisible();
      await shot(page, "dialog-suggested");
      await expectFits(page, `окно из блока ${String(width)}`);
      await expectNoViolations(page, `окно из блока ${String(width)}`);
      await dialog.getByRole("button", { name: "Отметить дублем" }).click();
      clicks += 1;
      await expect(
        page.getByRole("status").filter({ hasText: "Дубль письма" }).getByRole("link", {
          name: "ВХ-98/26",
        }),
      ).toBeVisible();
      console.log(`ПОХ-1 ${String(width)}: из блока — ${String(clicks)} нажатия`);
      expect(clicks).toBe(2);
      await page.evaluate("window.scrollTo(0, 0)");
      await shot(page, "card-duplicate");
      await expectNoViolations(page, `дубль ${String(width)}`);
    }
  });
});
