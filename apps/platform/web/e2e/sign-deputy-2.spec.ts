import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIGN-DEPUTY-2, -3: подписант замещён; подписывает он сам, остальным сказано, почему шаг не перейдёт заместителю.
// Снимки — `E2E_SCREENSHOT_DIR=docs/screens/sign-deputy-2`.
const ROUTE = "d2a00000-0000-4000-8000-000000000001";
const BLOCK = {
  signer: { id: "u-demo-director", name: "Демо Директоров" },
  deputy: { id: "u-demo-supply", name: "Демо Снабженцев" },
  until: "2026-12-31",
  cause: "no_authority",
  grant_by: [{ id: 9, name: "Демо Хранителев" }],
};

async function post(page: Page, path: string, body: unknown) {
  await page.evaluate(
    ([url, data]) =>
      fetch(url, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: data,
      }),
    [path, JSON.stringify(body)] as const,
  );
}

/** Только мок: договор ждёт подписи, а она стоит из-за замещения; окно подписи заведено на вошедшего. */
async function stallTheContract(page: Page, mine: boolean) {
  await post(page, "/api/v1/eds/projects/111/mock/signing-step", {
    visas: "collected",
    number: "CT-2026-111",
    awaiting: {
      waits_for: "sign",
      signing_step: "sign",
      signing_approval_id: mine ? ROUTE : null,
      who: [BLOCK.signer],
      block: BLOCK,
    },
  });
}

const CARD = `/eds/projects/${encodeURIComponent("ПР-2026-111")}`;

const SIZES = [
  { width: 1512, height: 982 },
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
  { width: 1920, height: 1080 },
] as const;
/** Второстепенные окна: широкие ширины выглядят одинаково, хватает крайних раскладок. */
const PAIR = [SIZES[0], SIZES[2]] as const;

async function check(page: Page, name: string, at: string) {
  await expectNoViolations(page, `${name} ${at}`);
  await settledScreenshot(page, name);
}

test.describe("SIGN-DEPUTY-2", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const size of SIZES) {
    const at = String(size.width);

    test(`a reader is told that only the signer signs, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "all@demo.example");
      await stallTheContract(page, false);
      await spaGoto(page, CARD);
      const note = page.getByTestId("signing-block");
      await expect(note).toContainText("Подписать может только Демо Директоров");
      await expect(note).toContainText("У заместителя Демо Снабженцев нет права подписи");
      await check(page, "reader-card", at);
    });

    test(`the deputy's row in «Задачи», ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "supply@demo.example");
      await stallTheContract(page, true);
      // список «Задач» уже прочитан при входе: читаем заново
      await page.reload();
      const row = page.getByText("Договор CT-2026-111: подписывает только Демо Директоров");
      await expect(row).toBeVisible();
      await expect(page.getByRole("link", { name: /Подписать.*CT-2026-111/ })).toHaveCount(0);
      await expect(page.getByRole("link", { name: /Открыть.*CT-2026-111/ })).toHaveCount(1);
      await row.scrollIntoViewIfNeeded();
      await check(page, "deputy-queue", at);
    });
  }

  for (const size of PAIR) {
    const at = String(size.width);

    test(`a warning in the employee card, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/org/u-demo-director");
      const deputy = page.getByRole("combobox", { name: "Кто замещает" });
      await deputy.scrollIntoViewIfNeeded();
      await deputy.click();
      await deputy.press("ArrowDown");
      await deputy.press("Enter");
      const warning = page.getByTestId("replacement-gap");
      await expect(warning).toContainText("нет права подписи");
      await warning.evaluate((node) => {
        node.scrollIntoView({ block: "center" });
      });
      await check(page, "employee-warning", at);
    });
  }

  for (const size of SIZES) {
    const at = String(size.width);

    test(`a warning when the replacement is set, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/me?part=deputy");
      const who = page.getByTestId("profile-deputy").getByRole("combobox");
      await who.click();
      await who.press("ArrowDown");
      await who.press("Enter");
      const warning = page.getByTestId("replacement-gap");
      await expect(warning).toContainText("нет права подписи");
      await warning.evaluate((node) => {
        node.scrollIntoView({ block: "center" });
      });
      await check(page, "replacement-warning", at);
    });
  }
});
