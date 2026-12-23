import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";

// Сторож помощника `spaGoto`: после него на экране уже новый раздел. Заголовок читается один раз, без повторов `expect` —
// так же, как это делает проверка «этого на экране нет», прошедшая по старому экрану.
test("spaGoto возвращается, когда экран сменился, а не только адрес", async ({ page }) => {
  await loginAndWait(page, "director@demo.example");
  for (const [path, heading] of [
    ["/crm/leads", "Лиды"],
    ["/eds/projects", "Проекты"],
    ["/dashboard/queue", "Задачи"],
  ] as const) {
    const previous = await page.locator("main h1").first().textContent();
    await spaGoto(page, path);
    const current = await page.locator("main h1").first().textContent();
    expect(current, `${path}: прежний экран «${String(previous)}»`).not.toBe(previous);
    expect(current).toContain(heading);
  }
});
