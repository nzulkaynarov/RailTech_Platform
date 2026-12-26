import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import {
  loginAndWait,
  openAvatarMenu,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
} from "./support/app";

// WAY-TEXTS-1: отказ ERP с одним кодом бэкенда говорит свой текст, длинные узбекские и английские строки не ломают блок
// сообщения на 1440 и 390. Снимки — в E2E_SCREENSHOT_DIR (docs/screens/way-texts-1).
const CASES = [
  { lang: "ru", item: null, codes: ["CONTRACT_DIRECTOR_DECIDES", "SECOND_FACTOR_SELF_RESET"] },
  {
    lang: "uz",
    item: "Özbekça",
    codes: [
      "NOT_COMPANY_OWNER",
      "ONLY_COMPANY_OWNER_OR_ADMIN",
      "AI_DAILY_CAP_REACHED",
      "NO_COMPANY",
      "TEMPLATE_NOT_EDITABLE",
    ],
  },
  {
    lang: "en",
    item: "English",
    codes: ["COMPANY_DO_NOT_WORK", "ROLE_PERMISSION_REQUIRED", "SERIALS_COUNT_MISMATCH"],
  },
] as const;

const PHONE = { ru: "Телефон", uz: "Telefon", en: "Phone" } as const;
const CONTACTS = { ru: /^Контакты/, uz: /^Kontaktlar/, en: /^Contacts/ } as const;
const SAVE = {
  ru: "Сохранить реквизиты",
  uz: "Rekvizitlarni saqlaş",
  en: "Save details",
} as const;

/**
 * Сохранение реквизитов отвечает отказом ERP, где названы только код бэкенда и тот, кто может. Подменяется `fetch` страницы,
 * а не `page.route`: запросы моков обслуживает service worker MSW, и до маршрутов Playwright они не доходят.
 */
async function refuseSave(page: Page, code: string): Promise<void> {
  await page.evaluate((backendCode) => {
    const holder = window as typeof window & { __realFetch?: typeof fetch };
    const real = (holder.__realFetch ??= window.fetch.bind(window));
    window.fetch = async (input, init) => {
      const request = new Request(input, init);
      if (request.method !== "PATCH" || !request.url.endsWith("/api/v1/admin/company")) {
        return real(request);
      }
      return Response.json(
        {
          code: "FORBIDDEN",
          message: "refused",
          source: "erp",
          details: { backend_status: 403, backend_code: backendCode },
          who_can: [{ name: "Демо Директоров" }],
        },
        { status: 403 },
      );
    };
  }, code);
}

for (const width of [1440, 390] as const) {
  for (const { lang, item, codes } of CASES) {
    test(`${String(width)} ${lang}: тексты отказов помещаются в блок сообщения`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile, "ширину задаёт сценарий");
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "admin@demo.example");
      if (item) {
        await openAvatarMenu(page);
        await page.getByRole("menuitem", { name: item }).click();
        await expect(page.locator("html")).toHaveAttribute("lang", lang);
      }
      await spaGoto(page, "/admin/company?part=details");
      await page.getByRole("button", { name: CONTACTS[lang], expanded: false }).click();
      for (const [index, code] of codes.entries()) {
        await refuseSave(page, code);
        await page
          .getByLabel(PHONE[lang], { exact: true })
          .fill(`+998 11 111 11 ${String(10 + index)}`);
        await page.getByRole("button", { name: SAVE[lang] }).first().click();
        const alert = page.locator(".pf-co-save [role=alert]").first();
        await expect(alert).toContainText("Демо Директоров");
        await expect(alert).not.toContainText(code.toLowerCase());
        await alert.evaluate((node) => {
          node.scrollIntoView({ block: "center" });
        });
        await waitForMotionEnd(page);
        expect(
          await page.evaluate(
            () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
          ),
        ).toBeLessThanOrEqual(0);
        await settledScreenshot(page, `refusal-${lang}-${code.toLowerCase()}`);
      }
      const axe = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .include(".pf-co-save")
        .analyze();
      expect(axe.violations).toEqual([]);
    });
  }
}
