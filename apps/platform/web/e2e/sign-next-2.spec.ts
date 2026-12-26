import { expect, test, type Locator, type Page } from "@playwright/test";

import { loginAndWait, openAvatarMenu, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIGN-NEXT-2: подвал окна на телефоне — столбик одной ширины, главная сверху; чью подпись ждут, видит и читатель карточки.
// Снимки — `E2E_SCREENSHOT_DIR=docs/screens/sign-next-2`.
const APPROVAL = "d1a00000-0000-4000-8000-000000000111";

async function waitingFor(page: Page, visas: string, awaiting: Record<string, unknown>) {
  // Только мок: состояние маршрута подписи по договору проекта
  await page.evaluate(
    (body) =>
      fetch("/api/v1/eds/projects/111/mock/signing-step", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body,
      }),
    JSON.stringify({ visas, number: "CT-2026-111", awaiting }),
  );
  await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
}

/** Tab walks the footer the way the eye does: `buttons` are listed in the visual order. */
async function expectFocusOrder(page: Page, buttons: Locator[]) {
  await buttons[0]?.focus();
  for (const button of buttons.slice(1)) {
    await page.keyboard.press("Tab");
    await expect(button).toBeFocused();
  }
}

/** On a phone the footer is a column: the buttons top to bottom as listed, all of one width. */
async function expectColumn(buttons: Locator[]) {
  const boxes = [];
  for (const button of buttons) {
    const box = await button.boundingBox();
    if (!box) throw new Error("button is not on the screen");
    boxes.push(box);
  }
  for (const [index, box] of boxes.entries()) {
    expect(Math.round(box.width)).toBe(Math.round(boxes[0]?.width ?? 0));
    if (index > 0) expect(box.y).toBeGreaterThan(boxes[index - 1]?.y ?? 0);
  }
}

test.describe("SIGN-NEXT-2", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 1920, 390] as const) {
    test(`the visa window and its remark dialog, ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 950 });
      await loginAndWait(page, "accountant@demo.example");
      await waitingFor(page, "pending", {
        waits_for: "visas",
        signing_step: "visa",
        who: [{ id: 3, name: "Демо Бухгалтеров" }],
        signing_who: [],
        signing_approval_id: APPROVAL,
      });
      await page.getByRole("button", { name: "Завизировать", exact: true }).click();
      const window = page.getByRole("dialog");
      await expect(window.locator("canvas").first()).toBeVisible();
      const yes = window.getByRole("button", { name: "Завизировать", exact: true });
      const no = window.getByRole("button", { name: "Вернуть с замечанием" });
      const cancel = window.getByRole("button", { name: "Отмена" });
      if (width === 390) await expectColumn([yes, no, cancel]);
      await expectNoViolations(page, `visa window ${String(width)}`);
      await settledScreenshot(page, "window-visa");
      await expectFocusOrder(page, width === 390 ? [yes, no, cancel] : [cancel, no, yes]);

      await no.click();
      const remark = page.getByRole("dialog", { name: "Замечание" });
      await expect(remark).toBeVisible();
      if (width === 390) {
        await expectColumn([
          remark.getByRole("button", { name: "Вернуть с замечанием" }),
          remark.getByRole("button", { name: "Отмена" }),
        ]);
      }
      await expectNoViolations(page, `remark dialog ${String(width)}`);
      await settledScreenshot(page, "dialog-remark");
    });
  }

  for (const [lang, menuItem, yes, no, cancel] of [
    ["uz", "Özbekça", "Vizalaş", "Izoh bilan qaytariş", "Bekor qiliş"],
    ["en", "English", "Endorse", "Return with a remark", "Cancel"],
  ] as const) {
    for (const width of [1512, 390] as const) {
      test(`the footer labels in ${lang}, ${String(width)}`, async ({ page }) => {
        await page.setViewportSize({ width, height: width === 390 ? 844 : 950 });
        await loginAndWait(page, "accountant@demo.example");
        await waitingFor(page, "pending", {
          waits_for: "visas",
          signing_step: "visa",
          who: [{ id: 3, name: "Демо Бухгалтеров" }],
          signing_who: [],
          signing_approval_id: APPROVAL,
        });
        await openAvatarMenu(page);
        await page.getByRole("menuitem", { name: menuItem }).click();
        await expect(page.locator("html")).toHaveAttribute("lang", lang);
        await spaGoto(page, `/dashboard/queue?signing=${APPROVAL}`);
        const window = page.getByRole("dialog");
        await expect(window.locator("canvas").first()).toBeVisible();
        const buttons = [yes, no, cancel].map((name) =>
          window.getByRole("button", { name, exact: true }),
        );
        for (const button of buttons) await expect(button).toBeVisible();
        if (width === 390) await expectColumn(buttons);
        await expectNoViolations(page, `visa window ${lang} ${String(width)}`);
        await settledScreenshot(page, `window-visa-${lang}`);
      });
    }
  }

  for (const width of [1512, 1920, 390] as const) {
    test(`the card says whose signature is awaited to a reader, ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await loginAndWait(page, "engineer@demo.example");
      await waitingFor(page, "collected", {
        waits_for: "sign",
        signing_step: "sign",
        who: [{ id: 3, name: "Демо Директоров" }],
        signing_who: [],
        signing_approval_id: null,
      });
      await expect(page.getByTestId("project-awaiting")).toHaveText(
        "Ждём подпись: Демо Директоров",
      );
      await expect(page.getByRole("button", { name: "Подписать" })).toHaveCount(0);
      await expectNoViolations(page, `reader card ${String(width)}`);
      await settledScreenshot(page, "project-reader");
    });
  }

  test("a confirmation dialog of the project card on a phone", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loginAndWait(page, "director@demo.example");
    await waitingFor(page, "collected", {
      waits_for: "sign",
      signing_step: "sign",
      who: [{ id: 3, name: "Демо Директоров" }],
      signing_who: [],
      signing_approval_id: APPROVAL,
    });
    await page.getByRole("button", { name: "Внести подписанный оригинал" }).click();
    const form = page.getByRole("dialog");
    const cancel = form.getByRole("button", { name: "Отмена" });
    await expect(cancel).toBeVisible();
    await expectColumn([form.getByRole("button", { name: "Внести", exact: true }), cancel]);
    await settledScreenshot(page, "dialog-original");
  });

  test("a confirmation on a phone: the action first, in the markup too", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/company");
    const links = page.getByRole("region", { name: "Адреса для ссылок команды" });
    await links.getByLabel("Адрес для ссылок в канале команды").fill("https://demo.example");
    // A real link: a synthetic popstate does not reach the unsaved guard
    await page
      .getByRole("navigation", { name: "Модули" })
      .getByRole("link", { name: "Контакты" })
      .click();
    const ask = page.getByRole("dialog", { name: "Выйти без сохранения?" });
    const leave = ask.getByRole("button", { name: "Выйти без сохранения" });
    const stay = ask.getByRole("button", { name: "Остаться" });
    await expectColumn([leave, stay]);
    await expectFocusOrder(page, [leave, stay]);
  });

  test("another form panel on a phone: the same footer", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/company");
    await page.getByRole("button", { name: /Банковские счета/ }).click();
    await page.getByRole("button", { name: "Добавить счёт" }).first().click();
    const form = page.getByRole("region", { name: "Новый банковский счёт" });
    const save = form.getByRole("button", { name: "Сохранить" });
    await expect(save).toBeVisible();
    await expectColumn([save, form.getByRole("button", { name: "Отмена" })]);
    await settledScreenshot(page, "form-bank-account");
  });
});
