import { expect, type Page, test } from "@playwright/test";

import { login } from "./support/app";

// OWN-COUNTERS-1: a number at a menu item is the number of rows of the view the item opens. The walk presses every item
// that has a number, in every module, and counts what is on the screen.
const ROLES = ["director", "manager", "accountant", "supply", "registrar"] as const;
const DIR = process.env["E2E_SCREENSHOT_DIR"];

/** Rows of the opened view, as the person sees them. */
async function rows(page: Page): Promise<number> {
  const main = page.getByRole("main");
  await expect(main.locator(".ant-skeleton")).toHaveCount(0);
  await page.waitForLoadState("networkidle");
  const path = new URL(page.url()).pathname;
  if (path === "/dashboard/queue") {
    return main.locator("section:not(.pf-waiting) li.pf-queue-row").count();
  }
  if (path === "/eds/mail") return main.locator(".pf-mail-list > li").count();
  return main.locator("table tbody tr:not(.pf-dt-totals):not([aria-hidden])").count();
}

test.describe("menu numbers equal the rows of the view they open", () => {
  test.skip(({ isMobile }) => isMobile, "the walk reads tables of the wide layout");

  for (const role of ROLES) {
    test(role, async ({ page }) => {
      await page.setViewportSize({ width: 1512, height: 900 });
      await login(page, `${role}@demo.example`);
      const rail = page.getByRole("navigation", { name: "Модули" });
      const menu = page.getByRole("navigation", { name: "Разделы модуля" });
      await expect(rail).toBeVisible();
      await page.waitForLoadState("networkidle");
      const modules = await rail
        .locator("a.pf-rail-item, a[href]")
        .evaluateAll((links) =>
          links.map((a) => a.getAttribute("href") ?? "").filter((h) => h.length > 1),
        );
      const seen: string[] = [];
      for (const home of [...new Set(modules)]) {
        await page.goto(home);
        await expect(menu).toBeVisible();
        await page.waitForLoadState("networkidle");
        const items = await menu.locator("a").evaluateAll((links) =>
          links
            .map((a) => ({
              href: a.getAttribute("href") ?? "",
              count: a.querySelector(".pf-badge")?.textContent ?? "",
              name: a.textContent,
            }))
            .filter((item) => item.count !== ""),
        );
        for (const item of items) {
          await menu.locator(`a[href="${item.href}"]`).click();
          await expect(page).toHaveURL((url) => url.pathname + url.search === item.href);
          await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
          const shown = Number.parseInt(item.count, 10);
          const name = item.name.replace(/\d.*$/, "");
          await expect
            .soft(page.getByRole("main").locator(".ant-skeleton"), `${role} ${name}`)
            .toHaveCount(0);
          await page.waitForTimeout(700);
          expect
            .soft(await rows(page), `${role}: «${name}» ${String(shown)} → ${item.href}`)
            .toBe(shown);
          seen.push(`${name} ${String(shown)} ${item.href}`);
          if (DIR) {
            const slug = `${role}-${new URL(page.url()).pathname.replaceAll("/", "_")}`;
            await page.screenshot({ path: `${DIR}/${slug}-1512.png` });
          }
        }
      }
      console.log(`${role}: ${seen.join(" | ")}`);
    });
  }
});

// The opened tab is the counted one, on a desktop and on a phone. Images: `E2E_SCREENSHOT_DIR`.
const OPENED = [
  {
    role: "accountant",
    home: "/eds/payments?show=all",
    item: "Финансы",
    tab: /Оплаты на подтверждение[^\d]*1$/,
  },
  { role: "registrar", home: "/eds/documents", item: "Почта", tab: /^Новые[^\d]*6$/ },
  { role: "manager", home: "/eds/documents", item: "Импорт", tab: /^Ждут проверки\s*2$/ },
  { role: "supply", home: "/erp/catalog", item: "Заявки", tab: /^Мои$/ },
  { role: "director", home: "/eds/documents", item: "Входящие", tab: /^Ждёт резолюции$/ },
  { role: "registrar", home: "/eds/documents", item: "Импорт", tab: /^Мои на проверке\s*1$/ },
] as const;

test.describe("the item with a number opens the tab the number counts", () => {
  test.skip(({ isMobile }) => isMobile, "the widths are set by the scenario");

  for (const { role, home, item, tab } of OPENED) {
    for (const width of [1512, 1280, 390] as const) {
      test(`${role} «${item}» ${String(width)}`, async ({ page }) => {
        await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
        await login(page, `${role}@demo.example`);
        await page.goto(home);
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        // below 1440 the submenu is collapsed until opened
        if (width < 1440) await page.getByRole("button", { name: /^Меню/ }).click();
        const menu = page.getByRole("navigation", { name: "Разделы модуля" });
        const link = menu.getByRole("link", { name: new RegExp(`^${item}`) });
        const badge = link.locator(".pf-badge");
        await expect(badge).toBeVisible();
        // the number is whole: not clipped by its item
        expect(await badge.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
        const count = await badge.textContent();
        const shot = async (name: string) => {
          if (DIR) await page.screenshot({ path: `${DIR}/${role}-${name}-${String(width)}.png` });
        };
        if (width === 390) await shot("menu");
        await link.click();
        const main = page.getByRole("main");
        const chosen = main.locator(
          '[role="tab"][aria-selected="true"], .ant-segmented-item-selected, [aria-pressed="true"]',
        );
        await expect(chosen.filter({ hasText: tab })).toHaveCount(1);
        await expect(main.locator(".ant-skeleton")).toHaveCount(0);
        if (item === "Заявки") await expect(main.getByText(`Всего: ${count ?? ""}`)).toBeVisible();
        await shot("view");
      });
    }
  }
});
