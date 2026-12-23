import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// OUT-D на MSW, 1512, 1280 и 390 px, axe WCAG 2.1 AA: ссылка счёта получателю без почты не дошла — строка счёта говорит
// «Дошло не до всех», в блоке ссылки причина и «Отозвать ссылку», кнопка повтора одна (в строке). Договор, ждущий
// согласования клиента, отправляется повторно тем же окном «Отправка».
const WIDTHS = [1512, 1280, 390] as const;
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

async function expectNoViolations(page: Page): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((v) => v.id)).toEqual([]);
}

for (const width of WIDTHS) {
  test(`не дошло: причина и один повтор, ${String(width)} px`, async ({ page, isMobile }) => {
    test.skip(isMobile, "ширины задаются здесь");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await page.evaluate(`window.localStorage.setItem("rt-pf-mock-link-failed", "on")`);
    await spaGoto(page, PROJECT);

    const failure = page.getByText("Не дошло: мессенджер не подключён.");
    await expect(failure).toBeVisible();
    await expect(page.getByText("Дошло не до всех.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Отправить повторно", exact: true })).toHaveCount(
      0,
    );
    await page.getByText("Дошло не до всех.").scrollIntoViewIfNeeded();
    await expectNoViolations(page);
    await settledScreenshot(page, "undelivered");
  });
}

test("договор у клиента отправляется повторно тем же окном", async ({ page, isMobile }) => {
  test.skip(isMobile, "ширина задаётся здесь");
  await page.setViewportSize({ width: 1512, height: 900 });
  // ПР-2026-105: договор на согласовании у клиента
  await loginAndWait(page, "accountant@demo.example");
  await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-105")}`);
  const resend = page.getByRole("button", { name: /^Отправить повторно договор/ });
  await resend.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText(/azamat@client\.example/)).toBeVisible();
  await expectNoViolations(page);
  await settledScreenshot(page, "contract-resend-window");
  const sent = page.waitForRequest(
    (request) =>
      request.method() === "POST" && /\/eds\/projects\/[^/]+\/contract$/.test(request.url()),
  );
  await dialog.getByRole("button", { name: "Отправить", exact: true }).click();
  expect((await sent).postData()).toContain("send_token");
  await expect(dialog).toHaveCount(0);
});
