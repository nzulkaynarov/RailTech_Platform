import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// SEC-EDS-1: a signature belongs to the content the signer saw — the window says the letter changed and offers one way
// on (MSW, 1512, 1280 and 390, geometry and axe).
const WIDTHS = [1512, 1280, 390] as const;
const ID = "00000000-0000-4000-8000-000000000999";
const AT = "2026-11-01T09:00:00Z";
const KEY = "rt-pf-mock-eds-documents";

const STATE = {
  documents: [
    {
      id: ID,
      kind: "letter_out",
      number: null,
      status: "draft",
      version: 1,
      subject: "Ответ на требование ГНК",
      text: "Направляем пояснения.",
      ownerId: "u-demo-universal",
      amount: null,
      due_date: null,
      file_ids: [],
      erp_deal_id: null,
      recipient: { name: "ГНИ Мирабадского района", inn: null, company_id: "7", contact_id: null },
      decisions: [],
      created_at: AT,
      updated_at: AT,
      replyTo: null,
      signing: { can_sign: true, reason: null, signer_id: "u-demo-director" },
      letter: {
        body: {
          version: 1,
          lang: "ru",
          doc: {
            type: "doc",
            content: [
              { type: "paragraph", content: [{ type: "text", text: "Направляем пояснения." }] },
            ],
          },
        },
        recipient_attention: "Начальнику ГНИ",
        recipient_email: "gni@example.uz",
        signatory_name: null,
        signatory_position: null,
        // still being built: the mock worker does not get to it until the test lets it
        pdf: {
          status: "pending",
          final: false,
          error: null,
          pages: null,
          requested_at: AT,
          ready_at: null,
        },
        pdfPolls: -1000,
        mailings: [],
        registration_requested: { ownerId: "u-demo-universal", at: AT },
      },
    },
  ],
  registry: [],
  files: {},
  next: { doc: 1000, memo: 100, application: 100, report: 100, outgoing: 100 },
};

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

test.describe("SEC-EDS-1: письмо изменили, пока окно подписи открыто", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`окно подписи, ширина ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await page.evaluate(
        `window.localStorage.setItem("${KEY}", ${JSON.stringify(JSON.stringify(STATE))})`,
      );
      await spaGoto(page, `/eds/documents?scope=all&doc=${ID}&panel=open`);
      const sign = page.getByRole("button", { name: "Подписать", exact: true });
      await expect(sign).toBeDisabled();
      const reason = page.getByText(
        "Письмо обновляется — подпишите, когда откроется новая редакция",
      );
      await reason.scrollIntoViewIfNeeded();
      await waitForMotionEnd(page);
      await settledScreenshot(page, "sign-waits");
      await expectNoViolations(page, `axe waits ${String(width)}`);
      await page.evaluate(`(() => {
        const state = JSON.parse(window.localStorage.getItem("${KEY}"));
        state.documents[0].letter.pdfPolls = 0;
        window.localStorage.setItem("${KEY}", JSON.stringify(state));
      })()`);
      await sign.click();
      const dialog = page.getByRole("dialog", { name: "Подписание исходящего письма" });
      await expect(dialog).toBeVisible();
      await waitForMotionEnd(page);
      await settledScreenshot(page, "sign-window");

      // The author edits the letter while the window is open.
      await page.evaluate(`(() => {
        const state = JSON.parse(window.localStorage.getItem("${KEY}"));
        state.documents[0].subject = "Ответ на требование ГНК, уточнённый";
        state.documents[0].content_changed_at = "2026-11-01T10:00:00Z";
        window.localStorage.setItem("${KEY}", JSON.stringify(state));
      })()`);
      await dialog.getByRole("button", { name: "Подписать письмо" }).click();
      await expect(dialog.getByText(/Письмо изменилось, пока было открыто у вас/)).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Подписать письмо" })).toHaveCount(0);
      await waitForMotionEnd(page);
      await settledScreenshot(page, "sign-changed");
      await expectNoViolations(page, `axe changed ${String(width)}`);

      await dialog.getByRole("button", { name: "Перечитать письмо" }).click();
      await expect(dialog).toBeHidden();
      await expect(page.getByText(/Изменено автором/)).toBeVisible();
      await page.getByText(/Изменено автором/).scrollIntoViewIfNeeded();
      await waitForMotionEnd(page);
      await settledScreenshot(page, "sign-reread");
      await expectNoViolations(page, `axe reread ${String(width)}`);
    });
  }

  for (const width of WIDTHS) {
    test(`PDF не построился и окно из формы, ширина ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      const failed = JSON.stringify(STATE).replace(
        '"pdf":{"status":"pending","final":false,"error":null',
        '"pdf":{"status":"failed","final":false,"error":"Письмо слишком большое для PDF"',
      );
      await page.evaluate(`window.localStorage.setItem("${KEY}", ${JSON.stringify(failed)})`);
      await spaGoto(page, `/eds/documents?scope=all&doc=${ID}&panel=open`);
      const reason = page.getByText("Не удалось построить PDF: Письмо слишком большое для PDF");
      await expect(page.getByRole("button", { name: "Подписать", exact: true })).toBeDisabled();
      await expect(page.getByRole("button", { name: "Повторить" })).toBeVisible();
      await reason.scrollIntoViewIfNeeded();
      await waitForMotionEnd(page);
      await settledScreenshot(page, "sign-failed");
      await expectNoViolations(page, `axe failed ${String(width)}`);

      // «Подписать и отправить» из формы: окно уже на экране, страницы ещё строятся.
      await page.evaluate(
        `window.localStorage.setItem("${KEY}", ${JSON.stringify(JSON.stringify(STATE))})`,
      );
      await page.reload();
      await spaGoto(page, `/eds/documents?scope=all&doc=${ID}&panel=open&sign=1`);
      const dialog = page.getByRole("dialog", { name: "Подписание исходящего письма" });
      await expect(dialog.getByRole("button", { name: "Подписать письмо" })).toBeDisabled();
      await expect(dialog.getByText(/Письмо обновляется/)).toBeVisible();
      await waitForMotionEnd(page);
      await settledScreenshot(page, "sign-window-waits");
      await expectNoViolations(page, `axe window waits ${String(width)}`);
    });
  }

  for (const width of WIDTHS) {
    test(`полномочие в силе: файл и начало не меняются, ширина ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/signing");
      await page.getByRole("button", { name: "Открыть полномочие: Демо Менеджеров" }).click();
      const card = page.getByRole("dialog", { name: "Полномочие: Демо Менеджеров" });
      const hint = card.getByText(/уже вступившего в силу, не меняется/);
      await expect(card.getByLabel("Действует с")).toBeDisabled();
      await hint.scrollIntoViewIfNeeded();
      await waitForMotionEnd(page);
      await settledScreenshot(page, "authority-locked");
      await expectNoViolations(page, `axe authority ${String(width)}`);
    });
  }
});
