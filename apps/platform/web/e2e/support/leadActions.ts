import type { Locator, Page } from "@playwright/test";

/*
 * Действия лида на телефоне (UI-LAYOUT-4): в полосе — главное и «Ещё», остальные и причины закрытия — в меню;
 * на компьютере каждое действие — своя кнопка.
 */
const onPhone = (page: Page): boolean => (page.viewportSize()?.width ?? 0) <= 600;

/** Открыть причины закрытия лида. */
export async function openLeadClose(page: Page, scope: Page | Locator = page): Promise<void> {
  const name = onPhone(page) ? /^Ещё: / : /^Закрыть: /;
  await scope.getByRole("button", { name }).click();
}

/** Нажать действие над лидом, которое не стоит на главной кнопке. */
export async function leadAction(page: Page, scope: Locator, name: string): Promise<void> {
  if (!onPhone(page)) {
    await scope.getByRole("button", { name }).click();
    return;
  }
  await scope.getByRole("button", { name: /^Ещё: / }).click();
  await page.getByRole("menuitem", { name }).click();
}

/** Кнопка, за которой на этой ширине лежит названное действие. */
export function leadActionHandle(page: Page, scope: Locator, name: string): Locator {
  return scope.getByRole("button", onPhone(page) ? { name: /^Ещё: / } : { name });
}
