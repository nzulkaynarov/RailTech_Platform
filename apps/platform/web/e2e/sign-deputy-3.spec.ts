import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIGN-DEPUTY-3: подписант, поставивший визу за замещаемого, этот документ не подписывает — видно до нажатия.
// Замещённый подписант подписывает сам. Снимки — `E2E_SCREENSHOT_DIR=docs/screens/sign-deputy-3`.
const ROUTE = "d3a00000-0000-4000-8000-000000000001";
const DIRECTOR = { id: "u-demo-director", name: "Демо Директоров" };
const ACCOUNTANT = { id: "u-demo-accountant", name: "Демо Бухгалтеров" };
const BAR = {
  signer: DIRECTOR,
  visas_for: [ACCOUNTANT],
  own_visa_by: [ACCOUNTANT],
  other_signers: [],
  end_replacement_by: [],
  grant_by: [{ id: 9, name: "Демо Хранителев" }],
};
const CARD = `/eds/projects/${encodeURIComponent("ПР-2026-111")}`;
/** The registry: one holder is replaced, another put a visa for someone and cannot sign */
const HOLDERS = [
  {
    crm_user_id: 41,
    erp_person_id: null,
    full_name: "Демо Директоров",
    position: "Директор",
    signs_off_system: false,
    replaced_by: "Демо Менеджеров",
    replaced_until: "2026-12-31",
  },
  {
    crm_user_id: 42,
    erp_person_id: null,
    full_name: "Демо Бухгалтеров",
    position: "Главный бухгалтер",
    signs_off_system: false,
    signature_bar: {
      ...BAR,
      signer: ACCOUNTANT,
      visas_for: [DIRECTOR],
      own_visa_by: [],
      other_signers: [DIRECTOR],
      off_system_signers: [],
      refusable: false,
      grant_by: [],
    },
  },
];
const SIZES = [
  { width: 1512, height: 982 },
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
  { width: 1920, height: 1080 },
] as const;

async function waitForSignature(page: Page, extra: object, row: object = {}) {
  await page.evaluate(
    (body) =>
      fetch("/api/v1/eds/projects/111/mock/signing-step", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body,
      }),
    JSON.stringify({
      visas: "collected",
      number: "CT-2026-111",
      row,
      awaiting: {
        waits_for: "sign",
        signing_step: "sign",
        signing_approval_id: ROUTE,
        who: [DIRECTOR],
        ...extra,
      },
    }),
  );
}

async function check(page: Page, name: string, at: string) {
  await expectNoViolations(page, `${name} ${at}`);
  await settledScreenshot(page, name);
}

test.describe("SIGN-DEPUTY-3", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const size of SIZES) {
    const at = String(size.width);

    test(`the barred signer's card, window and task, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      await waitForSignature(page, { signature_bar: BAR });
      await spaGoto(page, CARD);
      const note = page.getByTestId("signature-bar");
      await expect(note).toContainText("Вы поставили визу за Демо Бухгалтеров");
      await expect(page.getByRole("button", { name: "Подписать" })).toHaveCount(0);
      await check(page, "signer-card", at);

      await page.getByRole("button", { name: "Открыть", exact: true }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByTestId("signature-bar")).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Отказать" })).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Подписать" })).toHaveCount(0);
      await expect(dialog.locator(".ant-skeleton")).toHaveCount(0);
      await check(page, "signer-window", at);

      await spaGoto(page, "/dashboard/queue");
      // список «Задач» уже прочитан при входе: читаем заново
      await page.reload();
      // на телефоне список длиннее окна: смотрим только «Подписать»
      await page.getByRole("button", { name: /^Подписать \d+$/ }).click();
      const row = page.getByText("Договор CT-2026-111: вам подписать нельзя");
      await expect(row).toBeVisible();
      await row.scrollIntoViewIfNeeded();
      await check(page, "signer-queue", at);
    });

    test(`the barred signer whose deputy holds the step, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      const deputy = { id: "u-demo-manager", name: "Демо Менеджеров" };
      const bar = { ...BAR, own_visa_by: [], grant_by: [], choosable: false, deputy_signs: deputy };
      await waitForSignature(page, { signature_bar: bar }, { held_by: deputy.name });
      await spaGoto(page, CARD);
      await page.getByRole("button", { name: "Открыть", exact: true }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByTestId("signature-bar")).toContainText(
        "Подписывает заместитель: Демо Менеджеров.",
      );
      await expect(dialog.getByTestId("signature-bar")).toContainText("Подписать вам нельзя");
      await expect(dialog.getByTestId("signature-bar")).not.toContainText("Откажите");
      await expect(dialog.getByTestId("signing-held")).toHaveCount(0);
      await expect(dialog.locator(".ant-skeleton")).toHaveCount(0);
      await check(page, "deputy-signs", at);
    });

    test(`the barred deputy is told who can sign, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      const holder = { id: "u-demo-manager", name: "Демо Менеджеров" };
      const bar = { ...BAR, own_visa_by: [], grant_by: [], choosable: false, holder_signs: holder };
      await waitForSignature(page, { signature_bar: bar });
      await spaGoto(page, CARD);
      await page.getByRole("button", { name: "Открыть", exact: true }).click();
      const note = page.getByRole("dialog").getByTestId("signature-bar");
      await expect(note).toContainText("Подписать вам нельзя");
      await expect(note).toContainText("Подписать может Демо Менеджеров.");
      await expect(note).not.toContainText("Откажите");
      await expect(page.getByRole("dialog").locator(".ant-skeleton")).toHaveCount(0);
      await check(page, "holder-signs", at);
    });

    test(`a replaced signer signs himself, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      await waitForSignature(page, {});
      await spaGoto(page, CARD);
      await page.getByRole("button", { name: "Подписать" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByRole("button", { name: "Подписать" })).toBeVisible();
      await expect(dialog.locator(".ant-skeleton")).toHaveCount(0);
      await check(page, "signer-signs", at);
    });

    test(`the registry marks who is replaced and who cannot sign, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "accountant@demo.example");
      await page.evaluate(
        (body) =>
          fetch("/api/v1/eds/projects/105/mock/signer-mode", {
            method: "POST",
            headers: { "content-type": "application/json" },
            body,
          }),
        JSON.stringify({ mode: "several", holders: HOLDERS, bar: HOLDERS[1]?.signature_bar }),
      );
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-105")}`);
      await expect(page.getByTestId("signature-bar")).toContainText("Подписантом можно выбрать");
      await check(page, "card-cannot-be-named", at);

      await page.getByRole("button", { name: "На подпись" }).click();
      const choice = page.getByRole("dialog", { name: "Кто подписывает" });
      await expect(choice.getByText(/замещающий — Демо Менеджеров/)).toBeVisible();
      await check(page, "choice-replaced", at);

      await choice.getByRole("button", { name: "Внести подписанный оригинал" }).click();
      const original = page.getByRole("dialog", { name: "Подписанный оригинал" });
      await expect(original.getByTestId("signature-bar")).toBeVisible();
      await original.getByRole("combobox").click();
      await expect(page.locator('.ant-select-item-option[title="Демо Бухгалтеров"]')).toHaveClass(
        /option-disabled/,
      );
      await settledScreenshot(page, "original-barred");
    });

    test(`a contract on visas is not signed by the company yet, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "accountant@demo.example");
      await page.evaluate(() => {
        window.localStorage.setItem("rt-pf-mock-contract-template", "on");
        window.localStorage.setItem("rt-pf-mock-sign-ours-blocked", "on");
      });
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-104")}`);
      const panel = page.getByRole("region", { name: "Документы проекта" });
      await panel.getByRole("button", { name: "Сформировать проект договора по КП" }).click();
      await expect(panel.getByTestId("sign-ours-blocked")).toContainText("Договор на визах");
      await expect(panel.getByRole("button", { name: "Подписать от компании" })).toHaveCount(0);
      await panel.getByTestId("sign-ours-blocked").scrollIntoViewIfNeeded();
      await check(page, "sign-ours-waits", at);
    });

    for (const [name, action, row, mark] of [
      ["held-by-deputy", "sign", { held_by: "Демо Менеджеров" }, "signing-held"],
      ["visa-bars", "visa", { visa_bars_signature: true }, "visa-bars-signature"],
    ] as const) {
      test(`the signing window: ${name}, ${at}`, async ({ page }) => {
        await page.setViewportSize(size);
        await loginAndWait(page, "director@demo.example");
        await waitForSignature(page, { signing_step: action }, row);
        await spaGoto(page, CARD);
        await page
          .getByRole("button", { name: action === "visa" ? "Завизировать" : "Подписать" })
          .click();
        const dialog = page.getByRole("dialog");
        await expect(dialog.getByTestId(mark)).toBeVisible();
        await expect(dialog.locator(".ant-skeleton")).toHaveCount(0);
        await check(page, name, at);
      });
    }
  }
});
