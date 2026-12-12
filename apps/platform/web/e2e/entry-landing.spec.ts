import { expect, test } from "@playwright/test";

import { login } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { accessOf } from "./support/rbac";

// ENTRY-LANDING на MSW: сотрудник без «Главной» после входа попадает в свой первый раздел, а не в «Нет доступа»;
// в профиле «Лиды, которые ждут меня» заблокирован у того, кто лиды не ведёт. Снимки — при `E2E_SCREENSHOT_DIR`.
const WIDTHS = [1440, 390] as const;

async function seedRoleWithoutHome(page: import("@playwright/test").Page) {
  const access: Record<string, string> = { ...accessOf("REGISTRAR"), "crm.leads": "read" };
  delete access["dashboard.queue"];
  delete access["eds.projects"]; // «Проекты» — пункт «Главной»: без него «Главной» в меню нет вовсе
  const roles = [
    {
      id: "7",
      name: "Лиды + Документы",
      description: "",
      system: false,
      code: "tpl:REGISTRAR",
      version: 1,
      access,
      restricted_fields: [],
      updated_at: "2026-10-23T06:00:00.000Z",
    },
  ];
  await page.addInitScript(
    `window.localStorage.setItem("rt-pf-mock-roles", ${JSON.stringify(JSON.stringify(roles))})`,
  );
}

test.describe("Вход сотрудника без «Главной»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`первый раздел вместо «Нет доступа», ${String(width)}`, async ({ page }) => {
      await seedRoleWithoutHome(page);
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await login(page, "registrar@demo.example");

      await expect(page).toHaveURL(/\/crm\/leads/);
      await expect(page.getByText("Этот раздел недоступен для вашей роли")).toHaveCount(0);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await expectNoViolations(page, "первый раздел после входа");
      const dir = process.env["E2E_SCREENSHOT_DIR"];
      if (dir) await page.screenshot({ path: `${dir}/landing-${String(width)}.png` });

      // «/» (логотип) и 404 ведут туда же, прямой адрес недоступного раздела — по-прежнему «Нет доступа».
      await page.goto("/");
      await expect(page).toHaveURL(/\/crm\/leads/);
      await page.goto("/no-such-page");
      await page.getByRole("link", { name: /на главную/i }).click();
      await expect(page).toHaveURL(/\/crm\/leads/);
      await page.goto("/dashboard/queue");
      await expect(page.getByText("Этот раздел недоступен для вашей роли")).toBeVisible();
    });
  }

  for (const width of WIDTHS) {
    test(`профиль: «Лиды, которые ждут меня» заблокирован у не ведущего лиды, ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await seedRoleWithoutHome(page);
      await login(page, "registrar@demo.example");
      await expect(page).toHaveURL(/\/crm\/leads/);
      await page.goto("/me");
      const section = page.getByRole("region", { name: "Уведомления" });
      const leads = section.getByRole("switch", { name: "Лиды, которые ждут меня" });
      await expect(leads).toBeDisabled();
      await expect(section.getByText("Приходит тем, кто ведёт лиды")).toBeVisible();
      await expect(section.getByText(/сигналы о лидах идут письмом/)).toHaveCount(0);
      await expectNoViolations(page, "профиль, не ведёт лиды");
      const dir = process.env["E2E_SCREENSHOT_DIR"];
      if (dir) await section.screenshot({ path: `${dir}/profile-not-leads-${String(width)}.png` });
    });
  }
});
