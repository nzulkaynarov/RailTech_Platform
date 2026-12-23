import { type Page, expect } from "@playwright/test";

/*
 * Действия шапки карточки контрагента (UI-LAYOUT-6): на телефоне, когда их больше двух, кроме первого все лежат в «Ещё».
 */
const row = (page: Page) => page.locator(".pf-cp > .pf-fp-actions");

/** Открыть «Ещё», если действия на кнопке нет; вернуть его кнопку или пункт меню. */
export async function cardActionControl(page: Page, name: string) {
  const button = row(page).getByRole("button", { name, exact: true });
  const more = row(page).getByRole("button", { name: "Ещё" });
  await expect(button.or(more).first()).toBeVisible();
  if (await button.isVisible()) return button;
  await more.click();
  return page.getByRole("menuitem", { name, exact: true });
}

export async function cardAction(page: Page, name: string): Promise<void> {
  await (await cardActionControl(page, name)).click();
}

/** Действие предлагается (на кнопке или в «Ещё»); меню после проверки закрывается. */
export async function expectCardAction(page: Page, name: string): Promise<void> {
  const control = await cardActionControl(page, name);
  await expect(control).toBeVisible();
  if ((await control.getAttribute("role")) !== "menuitem") return;
  await row(page).getByRole("button", { name: "Ещё" }).click();
  await expect(page.getByRole("menu")).toBeHidden();
}

/** Действия нет ни на кнопке, ни в «Ещё». */
export async function expectNoCardAction(page: Page, name: string): Promise<void> {
  await expect(row(page).getByRole("button", { name, exact: true })).toHaveCount(0);
  const more = row(page).getByRole("button", { name: "Ещё" });
  if (!(await more.isVisible())) return;
  await more.click();
  await expect(page.getByRole("menu")).toBeVisible();
  await expect(page.getByRole("menuitem", { name, exact: true })).toHaveCount(0);
  await more.click();
  await expect(page.getByRole("menu")).toBeHidden();
}
