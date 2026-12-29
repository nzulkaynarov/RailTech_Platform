import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIGN-DEPUTY-2: подписант замещён, а подписать вместо него некому — настоящая причина и рабочий выход.
// Снимки — `E2E_SCREENSHOT_DIR=docs/screens/sign-deputy-2`.
const ROUTE = "d2a00000-0000-4000-8000-000000000001";
const LETTER = "00000000-0000-4000-8000-000000000998";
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

    test(`the signer's own card and window, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      await stallTheContract(page, true);
      await spaGoto(page, CARD);
      const note = page.getByTestId("signing-block");
      await expect(note).toContainText("Вы замещены по 31.12.2026");
      await expect(note.getByRole("link", { name: "Снять своё замещение" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Подписать" })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Открыть", exact: true })).toBeVisible();
      await check(page, "signer-card", at);

      await page.getByRole("button", { name: "Открыть", exact: true }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByTestId("signing-block")).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Отказать" })).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Подписать" })).toHaveCount(0);
      await expect(dialog.locator(".ant-skeleton")).toHaveCount(0);
      await check(page, "signer-window", at);
    });
  }

  for (const size of PAIR) {
    const at = String(size.width);

    test(`a reader with a working way out, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "all@demo.example");
      await stallTheContract(page, false);
      await spaGoto(page, CARD);
      const note = page.getByTestId("signing-block");
      await expect(note).toContainText("у заместителя Демо Снабженцев нет права подписи");
      await expect(
        note.getByRole("link", { name: "Снять замещение: Демо Директоров" }),
      ).toBeVisible();
      await check(page, "reader-card", at);
      await note.getByRole("link", { name: "Снять замещение: Демо Директоров" }).click();
      await expect(page).toHaveURL(/\/admin\/org\/u-demo-director/);
    });

    test(`«На подпись» is refused with the same note, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-104")}`);
      const panel = page.getByRole("region", { name: "Документы проекта" });
      await panel.getByRole("button", { name: "Сформировать проект договора по КП" }).click();
      await expect(panel.getByRole("button", { name: "На подпись" })).toBeVisible();
      await post(page, "/api/v1/eds/projects/104/mock/signer-mode", {
        mode: "absent",
        block: BLOCK,
      });
      await panel.getByRole("button", { name: "На подпись" }).click();
      await expect(page.getByRole("dialog").getByTestId("signing-block")).toContainText(
        "Подписать пока некому",
      );
      await check(page, "send-refused", at);
    });

    test(`a letter nobody can sign, ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "admin@demo.example");
      await page.evaluate((value) => {
        window.localStorage.setItem("rt-pf-mock-eds-documents", value);
      }, JSON.stringify(letterState()));
      await spaGoto(page, `/eds/documents?scope=all&doc=${LETTER}&panel=open`);
      await expect(page.getByTestId("signing-block")).toBeVisible();
      await expect(page.getByRole("button", { name: "Подписать" })).toHaveCount(0);
      await page.getByTestId("signing-block").scrollIntoViewIfNeeded();
      await check(page, "letter", at);
    });

    test(`the deputy's row in «Задачи», ${at}`, async ({ page }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "supply@demo.example");
      await stallTheContract(page, true);
      // список «Задач» уже прочитан при входе: читаем заново
      await page.reload();
      const row = page.getByText("Договор CT-2026-111: подписать пока некому");
      await expect(row).toBeVisible();
      await expect(page.getByRole("link", { name: /Подписать.*CT-2026-111/ })).toHaveCount(0);
      await expect(page.getByRole("link", { name: /Открыть.*CT-2026-111/ })).toHaveCount(1);
      await row.scrollIntoViewIfNeeded();
      await check(page, "deputy-queue", at);
    });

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

function letterState() {
  const at = "2026-11-01T09:00:00Z";
  return {
    documents: [
      {
        id: LETTER,
        kind: "letter_out",
        number: null,
        status: "draft",
        version: 1,
        subject: "Ответ на требование",
        text: "Направляем пояснения.",
        ownerId: "u-demo-admin",
        amount: null,
        due_date: null,
        file_ids: [],
        erp_deal_id: null,
        recipient: { name: "АО «Тест-Логистика»", inn: null, company_id: "7", contact_id: null },
        decisions: [],
        created_at: at,
        updated_at: at,
        replyTo: null,
        signing: { can_sign: false, reason: "no_authority", signer_id: null, block: BLOCK },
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
          recipient_attention: null,
          recipient_email: "office@demo.example",
          signatory_name: null,
          signatory_position: null,
          pdf: null,
          pdfPolls: 0,
          mailings: [],
          registration_requested: null,
        },
      },
    ],
    registry: [],
    files: {},
    next: { doc: 1000, memo: 100, application: 100, report: 100, outgoing: 100 },
  };
}
