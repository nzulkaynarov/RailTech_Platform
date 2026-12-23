import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { openLeadClose } from "./support/leadActions";

// LEAD-CLOSE-PATH на MSW: из карточки лида закрыть можно так, как разрешила CRM. Лид без ведущего — «Взять» и все исходы
// в «Закрыть»; чужой лид у администратора — те же исходы и строка «Лид ведёт …»; лид только с телефоном — на компьютере
// «Записать звонок» (итог и запись), на телефоне — ссылка «Позвонить». Обе ширины, axe на меню и окне.
const WIDTHS = [1512, 390] as const;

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

async function signInAt(page: Page, width: number, email: string): Promise<void> {
  await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
  if (page.url().startsWith("http")) await page.evaluate(`window.localStorage.clear()`);
  await loginAndWait(page, email);
}

async function openCard(page: Page, lead: string, name: string): Promise<void> {
  await spaGoto(page, `/crm/leads?lead=${lead}&panel=open&tab=card`);
  await expect(page.getByRole("heading", { level: 3, name })).toBeVisible();
}

test.describe("LEAD-CLOSE-PATH: закрыть из карточки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`лид без ведущего: «Взять» и все исходы в «Закрыть» — ${String(width)}`, async ({
      page,
    }) => {
      await signInAt(page, width, "manager@demo.example");
      await openCard(page, "L-2048", "Новый посетитель");
      await expect(page.getByRole("button", { name: "Взять", exact: true })).toBeVisible();
      await openLeadClose(page);
      for (const item of ["Заключено", "Отказ", "Спам", "Тест", "Дубль"]) {
        await expect(page.getByRole("menuitem", { name: item })).toBeVisible();
      }
      await page.getByRole("menuitem", { name: "Дубль" }).scrollIntoViewIfNeeded();
      await shot(page, "free-lead-menu");
      await expectNoViolations(page, `лид без ведущего ${String(width)}`);
    });

    test(`чужой лид у администратора: исходы и строка «Лид ведёт …» — ${String(width)}`, async ({
      page,
    }) => {
      await signInAt(page, width, "all@demo.example");
      await openCard(page, "L-2050", "Отабек Демо");
      await expect(
        page.getByText("Лид ведёт Демо Менеджеров: закрыв, вы берёте его на себя"),
      ).toBeVisible();
      await openLeadClose(page);
      await expect(page.getByRole("menuitem", { name: "Тест" })).toBeVisible();
      await page.getByRole("menuitem", { name: "Дубль" }).scrollIntoViewIfNeeded();
      await shot(page, "foreign-lead-menu");
      await expectNoViolations(page, `чужой лид у администратора ${String(width)}`);
    });

    test(`лид только с телефоном: звонок записывается, а не уходит в никуда — ${String(width)}`, async ({
      page,
    }) => {
      await signInAt(page, width, "manager@demo.example");
      await openCard(page, "L-2077", "Звонок Демо");
      if (width <= 600) {
        await page.getByRole("button", { name: /^Ещё: / }).click();
        await expect(page.getByRole("link", { name: "Позвонить" })).toBeVisible();
        await expect(page.getByRole("button", { name: "Записать звонок" })).toHaveCount(0);
        await shot(page, "phone-call-link");
        await expectNoViolations(page, `только телефон ${String(width)}`);
        return;
      }
      await expect(page.getByRole("link", { name: "Позвонить" })).toHaveCount(0);
      await page.getByRole("button", { name: "Записать звонок" }).click();
      const dialog = page.getByRole("dialog", { name: "Записать звонок" });
      await expect(dialog).toBeVisible();
      await dialog.getByRole("radio", { name: "не дозвонился" }).check();
      await dialog.getByRole("textbox").fill("Наберу завтра утром");
      await shot(page, "call-log");
      await expectNoViolations(page, `запись звонка ${String(width)}`);
      await dialog.getByRole("button", { name: "Записать" }).click();
      await expect(dialog).toBeHidden();
    });
  }
});
