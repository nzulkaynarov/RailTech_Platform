import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto, waitForMotionEnd } from "./support/app";

// DOC-CANCEL на MSW: бухгалтер отменяет договор, счёт и акт — у каждого причина обязательна; отменённые счёт и акт остаются
// в проекте зачёркнутыми со статусом «Отменён», а вместо отменённого счёта выставляется новый; подписанный договор кнопки
// отмены не имеет; axe (WCAG 2.1 AA); на 390 px форма отмены без горизонтальной прокрутки (@mobile).
const DOCS = { role: "region", name: "Документы проекта" } as const;
const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;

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

async function openProject(page: Page, n: number): Promise<void> {
  await spaGoto(page, PR(n));
  await expect(
    page.getByRole("heading", { level: 1, name: `Проект ПР-2026-${String(n).padStart(3, "0")}` }),
  ).toBeVisible();
}

async function settled(page: Page, name: string): Promise<void> {
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await shot(page, name);
}

test.describe("Отмена документов проекта", () => {
  test.skip(({ isMobile }) => isMobile, "сценарии на десктопе; телефон — блок @mobile");

  test("договор: причина обязательна, после отмены проект снова без договора", async ({ page }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openProject(page, 105);
    const docs = page.getByRole(DOCS.role, { name: DOCS.name });
    await docs.getByRole("button", { name: "Отменить договор…" }).click();
    const form = docs.getByRole("form", { name: "Отменить договор" });
    await expect(form.getByRole("button", { name: "Отменить договор" })).toBeDisabled();
    await form.getByLabel("Причина отмены").fill("Клиент передумал");
    await settled(page, "doc-cancel-contract");
    await expectNoViolations(page, "форма отмены договора");
    await form.getByRole("button", { name: "Отменить договор" }).click();
    await expect(docs.getByText("Проекта договора ещё нет.")).toBeVisible();
    await settled(page, "doc-cancel-contract-done");
  });

  test("акт: аннулирование с причиной; подписанный договор не отменяется", async ({ page }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openProject(page, 97);
    const docs = page.getByRole(DOCS.role, { name: DOCS.name });
    await expect(docs.getByRole("button", { name: "Отменить договор…" })).toHaveCount(0);
    await docs.getByRole("button", { name: "Аннулировать акт…" }).click();
    const form = docs.getByRole("form", { name: "Аннулировать акт" });
    await form.getByLabel("Причина аннулирования").fill("Ошибка в сумме");
    await expectNoViolations(page, "форма аннулирования акта");
    await form.getByRole("button", { name: "Аннулировать акт" }).click();
    const row = docs.locator("li.pf-doc--cancelled", { hasText: "АКТ-2026/051" });
    await expect(row).toBeVisible();
    await expect(row.getByText("Отменён", { exact: true })).toBeVisible();
    await expect(row.getByText(/Ошибка в сумме/)).toBeVisible();
    await settled(page, "doc-cancel-act-done");
  });

  test("счёт: выставить вручную, отменить с причиной, выставить новый — сделка не встаёт", async ({
    page,
  }) => {
    await loginAndWait(page, "accountant@demo.example");
    await openProject(page, 105);
    const docs = page.getByRole(DOCS.role, { name: DOCS.name });
    await docs.getByRole("button", { name: "Выставить счёт…" }).click();
    const create = docs.getByRole("form", { name: "Выставить счёт" });
    await expect(create.getByRole("button", { name: "Выставить счёт" })).toBeDisabled();
    await create.getByLabel("Сумма без НДС").fill("1 000,50");
    await create.getByLabel("Назначение").fill("Предоплата по договору");
    await expectNoViolations(page, "форма «Выставить счёт»");
    await shot(page, "doc-invoice-create");
    await create.getByRole("button", { name: "Выставить счёт" }).click();

    await docs.getByRole("button", { name: /^Отменить счёт / }).click();
    const cancel = docs.getByRole("form", { name: "Отменить счёт" });
    await expect(cancel.getByRole("button", { name: "Отменить счёт" })).toBeDisabled();
    await cancel.getByLabel("Причина отмены").fill("Выставили не тому покупателю");
    await expectNoViolations(page, "форма отмены счёта");
    await cancel.getByRole("button", { name: "Отменить счёт" }).click();

    const struck = docs.locator("li.pf-doc--cancelled", {
      hasText: "Выставили не тому покупателю",
    });
    await expect(struck).toBeVisible();
    await expect(struck.getByText("Отменён", { exact: true })).toBeVisible();
    // единственный счёт отменён — новый выставляется тут же
    await expect(docs.getByRole("button", { name: "Выставить счёт…" })).toBeVisible();
    await settled(page, "doc-invoice-cancelled");
  });
});

test.describe("Отмена документов проекта на телефоне", { tag: "@mobile" }, () => {
  test("форма отмены договора без горизонтальной прокрутки", async ({ page, isMobile }) => {
    test.skip(!isMobile, "узкий экран — проект mobile");
    await loginAndWait(page, "accountant@demo.example");
    await openProject(page, 105);
    const docs = page.getByRole(DOCS.role, { name: DOCS.name });
    await docs.getByRole("button", { name: "Отменить договор…" }).click();
    await docs.getByLabel("Причина отмены").fill("Клиент передумал");
    const overflow = await page.evaluate(
      "document.documentElement.scrollWidth - document.documentElement.clientWidth",
    );
    expect(overflow).toBeLessThanOrEqual(0);
    await settled(page, "doc-cancel-contract");
    await expectNoViolations(page, "форма отмены договора, 390");
  });

  test("счёт: формы выставления и отмены без горизонтальной прокрутки", async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, "узкий экран — проект mobile");
    await loginAndWait(page, "accountant@demo.example");
    await openProject(page, 105);
    const docs = page.getByRole(DOCS.role, { name: DOCS.name });
    await docs.getByRole("button", { name: "Выставить счёт…" }).click();
    const create = docs.getByRole("form", { name: "Выставить счёт" });
    await create.getByLabel("Сумма без НДС").fill("1 000,50");
    await create.getByLabel("Назначение").fill("Предоплата по договору");
    await expectNoViolations(page, "форма «Выставить счёт», 390");
    await shot(page, "doc-invoice-create");
    await create.getByRole("button", { name: "Выставить счёт" }).click();

    await docs.getByRole("button", { name: /^Отменить счёт / }).click();
    const cancel = docs.getByRole("form", { name: "Отменить счёт" });
    await cancel.getByLabel("Причина отмены").fill("Выставили не тому покупателю");
    const overflow = await page.evaluate(
      "document.documentElement.scrollWidth - document.documentElement.clientWidth",
    );
    expect(overflow).toBeLessThanOrEqual(0);
    await expectNoViolations(page, "форма отмены счёта, 390");
    await settled(page, "doc-invoice-cancel");
  });
});
