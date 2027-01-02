import { expect, test } from "@playwright/test";

import { withLongData } from "./support/longData";
import { companyYear, loginAndWait, settledScreenshot, spaGoto } from "./support/app";

// UI-GEOM-1: the main screens of a deal on a large display, at a laptop, a narrow window and a phone. `settledScreenshot` checks the
// geometry of each (e2e/support/geometry.ts); violations already known are listed in e2e/geometry-baseline.

const enc = encodeURIComponent;

const SCREENS: { name: string; path: string }[] = [
  { name: "home", path: "/dashboard/queue" },
  { name: "projects", path: "/eds/projects" },
  { name: "requests", path: "/erp/requests" },
  { name: "request-card", path: `/erp/requests?request=${enc("ЗВ-2026-120")}&panel=open&tab=task` },
  { name: "calculation", path: `/erp/calc/${enc("ЗВ-2026-097")}` },
  { name: "quote", path: `/eds/drafts/${enc("КП-2026/115")}` },
  { name: "contract", path: `/eds/projects/${enc("ПР-2026-097")}` },
  { name: "invoices", path: "/eds/payments" },
  { name: "invoice-card", path: "/eds/payments/142?panel=open&tab=payment" },
  { name: "stock-orders", path: "/erp/stock?view=orders" },
  { name: "order-card", path: `/erp/stock/${enc(`ЗП-${String(companyYear())}-029`)}` },
  { name: "project-card", path: `/eds/projects/${enc("ПР-2026-104")}` },
  { name: "catalog", path: "/erp/catalog" },
  { name: "catalog-card", path: "/erp/catalog?item=1" },
  { name: "leads", path: "/crm/leads" },
  { name: "lead-card", path: "/crm/leads?lead=L-2050&panel=open&tab=lead" },
  { name: "client-card", path: "/crm/clients?partner=2&panel=open&tab=card" },
  { name: "documents", path: "/eds/documents?scope=all" },
  { name: "letter-card", path: `/eds/inbox/${enc("ВХ-104/26")}` },
  { name: "approval-card", path: `/eds/approvals/${enc("СЗ-2026/014")}` },
  { name: "settings-sales", path: "/admin/sales" },
  { name: "settings-employees", path: "/admin/org?view=list" },
  { name: "person-card", path: "/admin/org/u-demo-accountant" },
  { name: "inbox", path: "/eds/inbox" },
  { name: "approvals", path: "/eds/approvals" },
  { name: "roles", path: "/admin/roles" },
  { name: "taxes", path: "/admin/taxes" },
  { name: "contacts", path: "/chats/contacts" },
  { name: "person-access", path: "/admin/org/u-demo-manager" },
  { name: "import-review", path: "/eds/imports?review=c0000000-0000-4000-8000-000000000144" },
];

const SIZES = [
  { width: 1920, height: 1080 },
  { width: 1512, height: 982 },
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
] as const;

/** The screen has drawn its own heading (on a phone the page `h1` may be hidden, a card has its own). */
const READY = "main h1:visible, main h2:visible, main h3:visible, [role=dialog] h3:visible";

test.describe("UI-GEOM-1 · geometry of the main screens", () => {
  test.skip(({ isMobile }) => isMobile, "the widths are set by the walk itself");

  for (const size of SIZES) {
    test(`main screens at ${String(size.width)}`, async ({ page }) => {
      test.setTimeout(180_000);
      await page.setViewportSize(size);
      await withLongData(page);
      await loginAndWait(page, "director@demo.example");
      for (const screen of SCREENS) {
        await spaGoto(page, screen.path);
        await expect(page.locator(READY).first()).toBeVisible();
        await page.waitForLoadState("networkidle");
        await settledScreenshot(page, `walk-${screen.name}`);
      }
    });
  }

  // What a reader does not see: the card while it is being edited, and a calculation line with its visa signed.
  for (const size of SIZES) {
    test(`edit mode and a signed visa at ${String(size.width)}`, async ({ page }) => {
      await page.setViewportSize(size);
      await withLongData(page);
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/org/u-demo-manager");
      await expect(page.locator(READY).first()).toBeVisible();
      await page.waitForLoadState("networkidle");
      await settledScreenshot(page, "walk-person-access-edit");
    });

    test(`a signed visa at ${String(size.width)}`, async ({ page }) => {
      await page.setViewportSize(size);
      await withLongData(page);
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, `/erp/calc/${enc("ЗВ-2026-097")}`);
      const confirm = page.getByRole("button", { name: /^Подтвердить строку «/ });
      await expect(confirm.first()).toBeVisible();
      const before = await confirm.count();
      await confirm.and(page.locator(":enabled")).first().click();
      await expect(confirm).toHaveCount(before - 1);
      await page.waitForLoadState("networkidle");
      await settledScreenshot(page, "walk-calculation-signed");
    });
  }
});
