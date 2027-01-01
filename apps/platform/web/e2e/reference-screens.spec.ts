import { type Page, expect, test } from "@playwright/test";

import {
  holdClock,
  loginAndWait,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
} from "./support/app";
import { assessScreen } from "./support/geometry";

// UI-REF-1: the reference screens of the Platform, listed in docs/architecture/ui-reference-screens.md. In the usual run
// it is a geometry check only (no pixel comparison); with E2E_SCREENSHOT_DIR it also writes the shots. Regenerate with
// `pnpm reference-screens`. A screen marked `reference` must have no layout violation at all, known ones included; the
// others wait for a new layout and are photographed as the "before".

/** Noon in Tashkent of a fixed day: mock data is counted from the page clock, so the shots repeat. */
const NOW = new Date("2026-12-24T12:00:00+05:00");

const SIZES = [
  { width: 1512, height: 982 },
  { width: 1920, height: 1080 },
  { width: 390, height: 844 },
] as const;

interface Screen {
  name: string;
  path: string;
  user?: string;
  reference: boolean;
  /** Opens a window or a panel over the address. */
  open?: (page: Page) => Promise<void>;
}

const enc = encodeURIComponent;

async function openSendWindow(page: Page): Promise<void> {
  await page
    .getByRole("form", { name: "Одобрение КП" })
    .getByRole("button", { name: "Одобрить КП" })
    .click();
  await expect(page.getByRole("dialog").getByRole("button", { name: "Открыть PDF" })).toBeVisible();
}

async function waitForSignedDocument(page: Page): Promise<void> {
  await expect(page.getByRole("dialog").locator("canvas").first()).toBeVisible();
}

const SCREENS: Screen[] = [
  { name: "tasks", path: "/dashboard/queue", reference: false },
  { name: "leads", path: "/crm/leads", reference: true },
  {
    name: "lead-conversation",
    path: "/crm/leads?lead=L-2081&panel=open&tab=dialog",
    user: "manager@demo.example",
    reference: false,
  },
  {
    name: "counterparty-card",
    path: "/crm/clients?partner=2&panel=open&tab=card",
    reference: false,
  },
  { name: "requests", path: "/erp/requests", reference: false },
  {
    name: "request-panel",
    path: `/erp/requests?request=${enc("ЗВ-2026-120")}&panel=open&tab=task`,
    reference: true,
  },
  { name: "calculation", path: `/erp/calc/${enc("ЗВ-2026-097")}`, reference: false },
  { name: "quote-card", path: `/eds/drafts/${enc("КП-2026/115")}`, reference: false },
  {
    name: "send-window",
    path: `/eds/drafts/${enc("КП-2026/115")}`,
    reference: true,
    open: openSendWindow,
  },
  {
    name: "signing-window",
    path: "/dashboard/queue?signing=d1a00000-0000-4000-8000-000000000001",
    reference: true,
    open: waitForSignedDocument,
  },
  { name: "projects", path: "/eds/projects", reference: false },
  { name: "project-card", path: `/eds/projects/${enc("ПР-2026-104")}`, reference: false },
  { name: "invoices", path: "/eds/payments", reference: true },
  {
    name: "invoice-card",
    path: "/eds/payments/142",
    user: "accountant@demo.example",
    reference: false,
  },
  { name: "stock", path: "/erp/stock", reference: false },
  {
    name: "supply-order",
    path: `/erp/stock/${enc(`ЗП-${String(new Date().getFullYear())}-028`)}`,
    reference: true,
  },
  { name: "catalog", path: "/erp/catalog", reference: false },
  { name: "documents", path: "/eds/documents?scope=all", reference: false },
  { name: "incoming-letter", path: `/eds/inbox/${enc("ВХ-104/26")}`, reference: false },
  { name: "employees", path: "/admin/org?view=list", reference: false },
  { name: "employee-card", path: "/admin/org/u-demo-accountant", reference: true },
  { name: "new-memo", path: "/eds/new?type=memo", reference: true },
  { name: "approval-card", path: `/eds/approvals/${enc("СЗ-2026/014")}`, reference: true },
  { name: "inbox", path: "/eds/inbox", reference: true },
  { name: "settings-company", path: "/admin/company", reference: false },
  { name: "settings-timing", path: "/admin/timing", user: "admin@demo.example", reference: true },
  { name: "settings-zones", path: "/admin/zones", reference: true },
  { name: "settings-sales", path: "/admin/sales", reference: false },
  { name: "settings-notifications", path: "/admin/notifications", reference: false },
];

/** The screen has drawn its own heading (on a phone the page `h1` may be hidden, a card has its own). */
const READY = "main h1:visible, main h2:visible, main h3:visible, [role=dialog] h3:visible";

test.describe("UI-REF-1 · reference screens", () => {
  test.skip(({ isMobile }) => isMobile, "the widths are set by the spec itself");

  for (const screen of SCREENS) {
    for (const size of SIZES) {
      test(`${screen.name} at ${String(size.width)}`, async ({ page }) => {
        await page.setViewportSize(size);
        await holdClock(page, NOW);
        await loginAndWait(page, screen.user ?? "director@demo.example");
        await spaGoto(page, screen.path);
        await expect(page.locator(READY).first()).toBeVisible();
        await page.waitForLoadState("networkidle");
        await screen.open?.(page);
        await page.waitForLoadState("networkidle");
        await waitForMotionEnd(page);
        await page.mouse.move(0, 0);
        await settledScreenshot(page, screen.name);
        if (screen.reference) {
          const { keys } = await assessScreen(page);
          expect.soft(keys, "a reference screen has no layout violations").toEqual([]);
        }
      });
    }
  }
});
