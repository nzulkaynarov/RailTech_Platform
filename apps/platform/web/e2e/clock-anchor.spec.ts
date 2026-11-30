import { expect, test } from "@playwright/test";

import { companyNoon, holdClock, loginAndWait, spaGoto } from "./support/app";

/**
 * ЧАСЫ-1: сторож «спек не зависит от часа суток». Мок-данные — «сейчас минус N минут» от часов страницы
 * (`fixtures/leads.ts`), интерфейс пишет «вчера» по календарю компании (Asia/Tashkent). Ловит: вход без якоря часов
 * (список контрагентов снова зависит от часа) и поломку самого якоря. Не ловит: спек, который сам ставит время
 * через `holdClock`, и дату, зашитую в моке календарём, — для них отдельные спеки (`time-left`).
 */
const COMPANY_HOUR = `new Intl.DateTimeFormat("en-GB", { hour: "2-digit", hour12: false, timeZone: "Asia/Tashkent" }).format(new Date())`;

test("вход ставит часы на полдень по Ташкенту: в списке контрагентов нет «вчера» в любой час запуска", async ({
  page,
}) => {
  await loginAndWait(page, "director@demo.example");
  expect(await page.evaluate<string>(COMPANY_HOUR)).toBe("12");
  await spaGoto(page, "/crm/clients");
  await expect(page.locator("main h1").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  await expect(page.locator("main").getByText("ООО Ровно-Сервис Демо")).toBeVisible();
  await expect(page.locator("main")).not.toContainText(/вчера|завтра/);
});

test("якорь считает день по настоящим часам: полночь и конец суток дают один и тот же полдень этого дня", () => {
  expect(companyNoon(new Date("2026-11-28T19:01:00Z")).toISOString()).toBe(
    "2026-11-29T07:00:00.000Z",
  );
  expect(companyNoon(new Date("2026-11-28T18:59:00Z")).toISOString()).toBe(
    "2026-11-28T07:00:00.000Z",
  );
  expect(companyNoon(new Date("2026-11-29T00:01:00Z")).toISOString()).toBe(
    "2026-11-29T07:00:00.000Z",
  );
  expect(companyNoon(new Date("2026-11-28T23:59:00Z")).toISOString()).toBe(
    "2026-11-29T07:00:00.000Z",
  );
});

test("без якоря в полночь по Ташкенту «90 минут назад» — вчера: ровно то, из-за чего краснел layout-1512", async ({
  page,
}) => {
  await holdClock(page, new Date("2026-11-28T19:30:00Z")); // 00:30 29.11 в Ташкенте
  await loginAndWait(page, "director@demo.example");
  await spaGoto(page, "/crm/clients");
  await page.waitForLoadState("networkidle");
  await expect(page.locator("main").getByText("ООО Ровно-Сервис Демо")).toBeVisible();
  await expect(page.locator("main")).toContainText(/вчера/);
});
