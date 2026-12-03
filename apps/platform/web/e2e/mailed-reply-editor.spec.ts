import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// MAIL-ED: ответ на письмо набирается в общем редакторе документов и с тем же помощником, что исходящее письмо
// («Подготовить текст», «Перевести на английский»); на MSW, обе ширины, axe.
const WIDTHS = [1512, 390] as const;
const REGISTRAR = "registrar@demo.example";
const MAIL_KEY = "rt-pf-mock-inbound-mail";

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(500);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

/** На экране нет горизонтальной прокрутки: ни у страницы, ни у карточки ответа. */
async function expectNoHorizontalScroll(page: Page, where: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - document.documentElement.clientWidth",
  );
  expect(overflow, `горизонтальная прокрутка: ${where}`).toBeLessThanOrEqual(0);
}

test.describe("MAIL-ED: ответ на письмо в общем редакторе", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("редактор с панелью, помощник готовит текст, ответ уходит", async ({ page }) => {
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      if (page.url().startsWith("http")) {
        await page.evaluate(
          `window.localStorage.removeItem("rt-pf-mock-session"); window.localStorage.removeItem("${MAIL_KEY}")`,
        );
      }
      await loginAndWait(page, REGISTRAR);
      await spaGoto(page, "/eds/mail/18");
      const editor = page.getByRole("textbox", { name: "Текст ответа" });
      await expect(editor).toBeVisible();
      // панель общего редактора: оформление, списки — как у исходящего письма
      await expect(page.getByRole("button", { name: "Подготовить текст" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Отправить ответ" })).toBeDisabled();
      await expectNoHorizontalScroll(page, `до набора, ${String(width)}`);
      await shot(page, "reply-editor-before");

      await page.getByRole("button", { name: "Подготовить текст" }).click();
      await page.getByLabel("О чём письмо").fill("Подтвердить срок поставки");
      await page.getByRole("button", { name: "Подготовить", exact: true }).click();
      await expect(editor).toContainText("Просим подтвердить срок поставки");
      await expect(page.getByRole("button", { name: "Отправить ответ" })).toBeEnabled();
      await expectNoHorizontalScroll(page, `после «Подготовить текст», ${String(width)}`);
      await shot(page, "reply-editor-assist");

      await waitForMotionEnd(page);
      const results = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .exclude("iframe.pf-mail-frame")
        .analyze();
      expect(
        results.violations.map(
          (v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`,
        ),
        `ответ ${String(width)}`,
      ).toEqual([]);

      await page.getByRole("button", { name: "Отправить ответ" }).click();
      await expect(page.getByText("Ответ отправлен", { exact: true }).first()).toBeVisible();
      await expectNoHorizontalScroll(page, `отправлено, ${String(width)}`);
      await shot(page, "reply-editor-sent");
    }
  });
});
