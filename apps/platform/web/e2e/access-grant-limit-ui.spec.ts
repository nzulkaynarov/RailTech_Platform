import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ACCESS-GRANT-LIMIT-UI на MSW: правило «выдавать не выше своего уровня» глазами. Невладелец задаётся списками в
// `rt-pf-mock-limits` (подсказки сервера `can_manage` / `can_grant`); владелец — без списков, всё доступно, как раньше.
const WIDTHS = [1440, 390] as const;
const PERSON = '[data-testid="cap-page"]';
const ABOVE = "Доступ выше вашего";

async function setLimits(
  page: Page,
  limits: {
    cannotManage: string[];
    cannotGrant: string[];
    cannotEdit?: string[];
    readerResources?: Record<string, string>;
  } | null,
): Promise<void> {
  await page.evaluate(
    `(() => {
      const key = "rt-pf-mock-limits";
      ${limits ? `window.localStorage.setItem(key, ${JSON.stringify(JSON.stringify(limits))});` : "window.localStorage.removeItem(key);"}
    })()`,
  );
}

async function openCard(page: Page, id: string): Promise<void> {
  await spaGoto(page, `/admin/org/${id}`);
  await expect(page.locator(PERSON).getByRole("heading", { level: 1 })).toBeVisible();
}

for (const width of WIDTHS) {
  test.describe(`невладелец платформы, ${String(width)}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "admin@demo.example");
    });

    test("форма выдачи: наборы выше уровня затенены с причиной, остальные доступны", async ({
      page,
    }) => {
      await setLimits(page, { cannotManage: [], cannotGrant: ["1", "2"] });
      await openCard(page, "u-demo-supply");
      const card = page.locator(PERSON);
      await card.getByRole("button", { name: "Изменить роли" }).click();
      const director = card.getByRole("checkbox", { name: /^Директор/ });
      await expect(director).toBeDisabled();
      await expect(card.getByRole("checkbox", { name: /^Администратор/ })).toBeDisabled();
      await expect(card.getByRole("checkbox", { name: /^Бухгалтер/ })).toBeEnabled();
      await expect(card.getByText(ABOVE).first()).toBeVisible();
      await expectNoViolations(page, `form ${String(width)}`);
      await settledScreenshot(page, "grant-form-shaded");
    });

    test("карточка человека выше уровня: действия затенены, код не спрашивается", async ({
      page,
    }) => {
      await setLimits(page, { cannotManage: ["u-demo-director"], cannotGrant: [] });
      await openCard(page, "u-demo-director");
      const card = page.locator(PERSON);
      for (const name of [
        "Изменить роли",
        "Сбросить пароль",
        "Сбросить второй фактор",
        "Отключить сотрудника",
      ]) {
        await expect(card.getByRole("button", { name })).toBeDisabled();
      }
      await expect(card.getByText(ABOVE).first()).toBeVisible();
      await card.getByRole("button", { name: "Сбросить второй фактор" }).click({ force: true });
      await expect(page.getByText("Введите код из приложения")).toHaveCount(0);
      await expectNoViolations(page, `card above ${String(width)}`);
      await settledScreenshot(page, "grant-card-above");
    });

    test("короткий отказ: права владельца отдельно, не больше трёх разделов, «и ещё N»", async ({
      page,
    }) => {
      await setLimits(page, { cannotManage: [], cannotGrant: [] });
      await openCard(page, "u-demo-supply");
      const card = page.locator(PERSON);
      await card.getByRole("button", { name: "Изменить роли" }).click();
      await card.getByRole("checkbox", { name: /^Директор/ }).check();
      // права поменялись, пока страница была открыта: подсказки устарели, отказ приходит от сервера
      await setLimits(page, { cannotManage: [], cannotGrant: ["2"] });
      await card.getByRole("button", { name: "Сохранить" }).click();
      const alert = card.getByRole("alert");
      await expect(alert).toContainText("Вы не можете выдать больше, чем имеете сами:");
      await expect(alert).toContainText("и ещё");
      await expect(alert).toContainText(" — полный доступ");
      await expect(alert).not.toContainText("Главная · Проекты");
      expect(((await alert.textContent()) ?? "").split(";").length).toBeLessThanOrEqual(5);
      await expectNoViolations(page, `denial ${String(width)}`);
      await settledScreenshot(page, "grant-denial-short");
    });

    test("список сотрудников: у строки выше уровня одна пометка", async ({ page }) => {
      await setLimits(page, { cannotManage: ["u-demo-director"], cannotGrant: [] });
      await spaGoto(page, "/admin/org");
      await expect(page.getByText("Сотрудников: 11")).toBeVisible();
      await expect(page.getByText(ABOVE)).toHaveCount(1);
      // строка с пометкой — в кадре снимка (на 390 список длиннее экрана)
      await page.getByText(ABOVE).scrollIntoViewIfNeeded();
      await expect(page.getByText(ABOVE)).toBeInViewport();
      await expectNoViolations(page, `list ${String(width)}`);
      await settledScreenshot(page, "grant-list-above");
    });

    test("«Роли и права»: набор, который держит человек выше уровня, затенён до нажатия", async ({
      page,
    }) => {
      await setLimits(page, { cannotManage: [], cannotGrant: [], cannotEdit: ["4"] });
      await spaGoto(page, "/admin/roles?role=4&panel=open&tab=role");
      const side = page.locator("#pf-context-panel");
      await expect(side.getByLabel("Название")).toBeDisabled();
      await expect(side.getByRole("button", { name: "Сохранить роль" })).toBeDisabled();
      await expect(
        side.getByText("Эту роль держит сотрудник с доступом выше вашего: менять её нельзя."),
      ).toBeVisible();
      await expectNoViolations(page, `role locked ${String(width)}`);
      await settledScreenshot(page, "role-locked");
    });

    test("«Роли и права»: набор сам выше вашего уровня затенён, причина — отказ выдачи", async ({
      page,
    }) => {
      await setLimits(page, {
        cannotManage: [],
        cannotGrant: [],
        cannotEdit: ["4"],
        readerResources: { admin: "full" },
      });
      await page.reload(); // профиль читается при загрузке страницы
      await spaGoto(page, "/admin/roles?role=4&panel=open&tab=role");
      const side = page.locator("#pf-context-panel");
      await expect(side.getByLabel("Название")).toBeDisabled();
      await expect(side.getByRole("button", { name: "Сохранить роль" })).toBeDisabled();
      await expect(side.getByText(/^Вы не можете выдать больше, чем имеете сами: /)).toBeVisible();
      await expectNoViolations(page, `role above own ${String(width)}`);
      await settledScreenshot(page, "role-above-own");
    });

    test("владелец платформы: набор в «Роли и права» доступен", async ({ page }) => {
      await setLimits(page, null);
      await spaGoto(page, "/admin/roles?role=4&panel=open&tab=role");
      const side = page.locator("#pf-context-panel");
      await expect(side.getByLabel("Название")).toBeEnabled();
      await expectNoViolations(page, `role owner ${String(width)}`);
      await settledScreenshot(page, "role-owner");
    });

    test("владелец платформы: всё доступно, причин нет", async ({ page }) => {
      await setLimits(page, null);
      await openCard(page, "u-demo-supply");
      const card = page.locator(PERSON);
      await card.getByRole("button", { name: "Изменить роли" }).click();
      await expect(card.getByRole("checkbox", { name: /^Директор/ })).toBeEnabled();
      await expect(card.getByRole("checkbox", { name: /^Администратор/ })).toBeEnabled();
      await expect(card.getByText(ABOVE)).toHaveCount(0);
      await expectNoViolations(page, `owner ${String(width)}`);
      await settledScreenshot(page, "grant-owner-all");
    });
  });
}
