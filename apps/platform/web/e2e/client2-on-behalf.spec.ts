import AxeBuilder from "@axe-core/playwright";
import { type Locator, type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { chooseOption } from "./support/fields";

// КЛИЕНТ-ЗА-2 на MSW, 1512×982 и 390 px, axe WCAG 2.1 AA: сотрудник записывает приёмку поставки, претензию, закрытие
// претензии и приёмку акта со слов клиента — клиент в кабинет не входит. Проект ПР-2026-097.
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/client2), если он задан.
const WIDTHS = [1512, 390] as const;
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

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

async function shot(page: Page, name: string, fullPage = true): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await waitForMotionEnd(page);
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage });
}

async function scrollTo(target: Locator): Promise<void> {
  await expect(async () => {
    await target.scrollIntoViewIfNeeded({ timeout: 2000 });
  }).toPass({ timeout: 10_000 });
}

async function source(dialog: Locator, person: string): Promise<void> {
  await chooseOption(dialog.getByLabel("Как клиент сообщил"), "телефон");
  await dialog.getByLabel("Кто со стороны клиента").fill(person);
}

test.describe("КЛИЕНТ-ЗА-2: поставка и акт за клиента", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`поставка: претензия, закрытие, приёмка, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, PROJECT);
      const card = page.locator(".ant-card", {
        has: page.getByRole("heading", { name: "Исполнение" }),
      });
      await card.getByRole("button", { name: "Доставлено" }).click();
      const delivered = page.getByRole("dialog", { name: "Доставлено клиенту" });
      await delivered.getByRole("button", { name: "Сохранить" }).click();
      await expect(delivered).toHaveCount(0);

      const first = "Светофор постоянного света";
      await expect(card.getByRole("button", { name: `Претензия клиента: ${first}` })).toBeVisible();
      await scrollTo(card);
      await expectNoViolations(page, `поставка с действиями за клиента ${String(width)}`);
      await shot(page, "client2-delivery-actions");

      await card.getByRole("button", { name: `Претензия клиента: ${first}` }).click();
      const claim = page.getByRole("dialog", { name: "Претензия клиента" });
      await source(claim, "Каримов А.");
      await claim.getByLabel("Что не так").fill("Два светофора с трещиной");
      await expectNoViolations(page, `окно претензии ${String(width)}`);
      await shot(page, "client2-dialog-claim", false);
      await claim.getByRole("button", { name: "Сохранить" }).click();
      await expect(claim).toHaveCount(0);

      const lines = card.getByRole("region", { name: "Строки поставки" });
      await expect(lines.getByText("Претензия: Два светофора с трещиной")).toBeVisible();
      await scrollTo(lines);
      await expectNoViolations(page, `строка с претензией ${String(width)}`);
      await shot(page, "client2-line-disputed");

      await card.getByRole("button", { name: `Претензия закрыта: ${first}` }).click();
      const settle = page.getByRole("dialog", { name: "Претензия закрыта" });
      await chooseOption(settle.getByLabel("Итог"), "Заменено");
      await settle.getByLabel("Заметка").fill("Привезли новые");
      await shot(page, "client2-dialog-settle", false);
      await settle.getByRole("button", { name: "Сохранить" }).click();
      await expect(settle).toHaveCount(0);
      await expect(lines.getByText("Закрыто: Заменено. Привезли новые")).toBeVisible();

      await card.getByRole("button", { name: "Клиент принял", exact: true }).click();
      const accept = page.getByRole("dialog", { name: "Клиент принял поставку" });
      await source(accept, "Каримов А.");
      await expectNoViolations(page, `окно приёмки ${String(width)}`);
      await shot(page, "client2-dialog-accept", false);
      await accept.getByRole("button", { name: "Сохранить" }).click();
      await expect(accept).toHaveCount(0);
      await expect(card.getByText("Принято клиентом").first()).toBeVisible();
      await scrollTo(card);
      await expectNoViolations(page, `поставка принята ${String(width)}`);
      await shot(page, "client2-delivery-accepted");
    });

    test(`акт: клиент принял заметкой, проект «Выполнено», ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, PROJECT);
      const docs = page.getByRole("region", { name: "Документы проекта" });
      await expect(docs.getByText(/Акт у клиента на приёмке/)).toBeVisible();
      const open = docs.getByRole("button", { name: "Клиент принял", exact: true });
      await scrollTo(open);
      await expectNoViolations(page, `акт: кнопка ${String(width)}`);
      await shot(page, "client2-act-button");

      await open.click();
      const dialog = page.getByRole("dialog", { name: "Клиент принял акт" });
      await source(dialog, "Каримов А.");
      await dialog.getByLabel("Заметка").fill("Подтвердил по телефону");
      await expectNoViolations(page, `окно акта ${String(width)}`);
      await shot(page, "client2-dialog-act", false);
      await dialog.getByRole("button", { name: "Сохранить" }).click();
      await expect(dialog).toHaveCount(0);

      await expect(
        page.getByText("Проект выполнен: акт принят, все счета оплачены."),
      ).toBeVisible();
      await scrollTo(docs);
      await expectNoViolations(page, `проект выполнен ${String(width)}`);
      await shot(page, "client2-project-done");
    });
  }
});
