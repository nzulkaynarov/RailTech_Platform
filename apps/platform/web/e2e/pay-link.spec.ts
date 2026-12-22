import { type Page, expect, test } from "@playwright/test";

import { confirmDialog, loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { pickFiles } from "./support/fields";

// PAY-LINK-1: платёж не проходит мимо платёжки клиента молча. Одна платёжка подставлена; из двух — та, чья сумма
// совпадает; без однозначной суммы выбирает бухгалтер; «Другой платёж» — явный выбор. 1440 и 390 px, axe.
const WIDTHS = [1440, 390] as const;

async function openCard(page: Page): Promise<void> {
  await spaGoto(page, "/eds/payments/145");
  await expect(page.getByRole("heading", { level: 1, name: "СЧ-2026/145" })).toBeVisible();
}

for (const width of WIDTHS) {
  test(`платёжка на проверке: выбор в форме, ${String(width)} px`, async ({ page, isMobile }) => {
    test.skip(isMobile, "обе ширины задаются здесь");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await openCard(page);

    const form = page.getByRole("form", { name: "Подтверждение оплаты" });
    const submit = form.getByRole("button", { name: /^Подтвердить (частичную )?оплату$/ });
    const amount = form.getByLabel(/Сумма по выписке/);
    const shot = async (name: string): Promise<void> => {
      await submit.scrollIntoViewIfNeeded();
      await settledScreenshot(page, name);
      await expectNoViolations(page, `${name} ${String(width)}`);
    };

    await expect(form.getByRole("radio", { name: "платёжка-0127.pdf" })).toBeChecked();
    await shot("one-proof");

    // окно подтверждения называет платёжку
    await submit.click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText(/^28\s000\s000\sсум · поступление/)).toBeVisible();
    await expect(dialog.getByText("Поручение: платёжка-0127.pdf")).toBeVisible();
    await settledScreenshot(page, "confirm-window");
    await expectNoViolations(page, `окно подтверждения ${String(width)}`);
    await dialog.getByRole("button", { name: "Отмена" }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);

    await page.getByRole("button", { name: "Приложить платёжное поручение" }).click();
    const attach = page.getByRole("form", { name: "Платёжное поручение клиента" });
    await pickFiles(attach.locator("input[type=file]"), {
      name: "платёжка-повтор.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4 demo"),
    });
    await attach.getByRole("button", { name: "Приложить", exact: true }).click();
    await expect(form.getByRole("radio", { name: /платёжка-повтор\.pdf/ })).toBeVisible();
    // список изменился при открытой форме: подставленное системой снято
    await expect(form.getByRole("radio", { name: /платёжка-0127\.pdf/ })).not.toBeChecked();
    // открыли счёт заново — из двух подставлена та, чья сумма совпадает
    await spaGoto(page, "/eds/payments");
    await expect(page.getByRole("heading", { level: 1, name: "Финансы" })).toBeVisible();
    await openCard(page);
    await expect(form.getByRole("radio", { name: /платёжка-0127\.pdf/ })).toBeChecked();
    await shot("two-proofs-sum-match");

    await amount.fill("1000000");
    await expect(submit).toBeDisabled();
    await shot("two-proofs-choose");

    await form.getByRole("radio", { name: "Другой платёж" }).check();
    await expect(submit).toBeEnabled();
    await shot("another-payment");

    await submit.click();
    await confirmDialog(page);
    await expect(page.getByText(/Частичная оплата подтверждена/)).toBeVisible();
    // обе платёжки по-прежнему ждут: платёж был не по ним
    await expect(form.getByRole("radio", { name: /платёжка-/ })).toHaveCount(2);
  });
}

for (const width of WIDTHS) {
  test(`лист «Оплата» со списка: тот же выбор, ${String(width)} px`, async ({ page, isMobile }) => {
    test.skip(isMobile, "обе ширины задаются здесь");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, "/eds/payments?show=proofs");
    await page.getByRole("link", { name: "Показать счёт СЧ-2026/145 в боковом окне" }).click();

    const form = page.getByRole("form", { name: "Подтверждение оплаты" });
    await expect(form.getByRole("radiogroup", { name: "Платёжное поручение" })).toBeVisible();
    await expect(form.getByRole("radio", { name: /платёжка-0127\.pdf/ })).toBeChecked();
    await expect(form.getByRole("radio", { name: "Другой платёж" })).toBeVisible();
    await settledScreenshot(page, "sheet-payment");
    await expectNoViolations(page, `лист «Оплата» ${String(width)}`);
  });
}

for (const width of WIDTHS) {
  test(`окно подтверждения: сумма не как в поручении, ${String(width)} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "обе ширины задаются здесь");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await openCard(page);

    const form = page.getByRole("form", { name: "Подтверждение оплаты" });
    await form.getByLabel(/Сумма по выписке/).fill("448000");
    await form.getByRole("radio", { name: /платёжка-0127\.pdf/ }).check();
    await form.getByRole("button", { name: "Подтвердить частичную оплату" }).click();

    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText(/^448\s000\sсум · поступление/)).toBeVisible();
    await expect(
      dialog.getByText(/^В поручении 28\s000\s000\sсум, а записывается 448\s000\sсум\.$/),
    ).toBeVisible();
    await expect(
      dialog.getByRole("button", { name: "Подтвердить частичную оплату" }),
    ).toBeEnabled();
    await settledScreenshot(page, "window-mismatch");
    await expectNoViolations(page, `окно: суммы расходятся ${String(width)}`);
  });
}
