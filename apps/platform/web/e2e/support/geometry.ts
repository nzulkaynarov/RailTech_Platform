import { existsSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { type Page, type Request, expect, test } from "@playwright/test";

import { type Exclusion, type Geometry, type Kit, collectGeometry } from "./geometry.browser";

export type { Geometry, GeometryRule, Violation } from "./geometry.browser";

/** Containers where tight or uneven buttons are the control itself, not a defect (ui-standard.md §11). */
export const GROUPED_CONTROLS: readonly Exclusion[] = [
  { selector: ".ant-segmented", reason: "segmented control: one control made of segments" },
  { selector: ".ant-radio-group", reason: "radio buttons drawn as one bar" },
  { selector: ".ant-pagination", reason: "pagination: page numbers stand as one strip" },
  { selector: ".ant-space-compact", reason: "AntD compact group: glued on purpose" },
  { selector: ".ant-btn-group", reason: "AntD button group: glued on purpose" },
  { selector: ".ant-input-group", reason: "input with an attached button" },
  { selector: ".ant-input-search", reason: "search field with its own button" },
  { selector: ".ant-input-number", reason: "stepper inside the number field" },
  { selector: ".ant-picker", reason: "calendar field and its panel" },
  { selector: ".ant-select", reason: "the selector's own clear and remove marks" },
  { selector: ".ant-tabs-nav", reason: "tab bar" },
  { selector: ".ant-menu", reason: "menu: a list of items, not buttons" },
  { selector: ".ant-steps", reason: "step bar" },
  { selector: ".fc-button-group", reason: "calendar view switch" },
];

/** The norms come from the shared tokens, so the check and the styles cannot drift apart. */
function tokens(): {
  density: { touchTargetMin: number };
  control: { buttonMax: number; short: number; medium: number; long: number; detached: number };
} {
  const file = join(
    dirname(fileURLToPath(import.meta.url)),
    "../../../../../packages/ui-tokens/tokens.json",
  );
  return JSON.parse(readFileSync(file, "utf8")) as ReturnType<typeof tokens>;
}

/** Where a wide control is the right one (ui-standard.md §4); every entry names its reason. */
export const STRETCH_EXEMPT: readonly Exclusion[] = [
  { selector: "textarea, .ant-input-textarea-affix-wrapper", reason: "multi-line text" },
  { selector: ".ProseMirror, .pf-body-editor", reason: "rich text editor and its tools" },
  { selector: ".pf-gsearch", reason: "search field of the application header" },
  { selector: ".pf-create-body > .ant-input-search", reason: "search field of the create window" },
  { selector: "td, th", reason: "a table cell: the column sets the width" },
];

/** `detached-field`: a gap across these blocks, or inside these bars, is meant. */
export const APART_BLOCKS: readonly Exclusion[] = [
  {
    selector: ".ant-card, .pf-card, .pf-cap-box, aside, .pf-panel-frame, .pf-fp-block",
    reason: "separate blocks of a page",
  },
  {
    selector: ".pf-filter-bar, .ant-card-head, .pf-msg-composer-bar",
    reason: "a toolbar with its action on the right",
  },
  { selector: "td, th", reason: "a table: the columns set the places" },
  {
    selector: ".pf-gsearch",
    reason: "the search of the application header, after the breadcrumbs",
  },
];

const NUMBER = ".ant-input-number";

/** What the shared rules need to know about the Platform (AntD). */
export const PLATFORM_KIT: Kit = {
  groups: GROUPED_CONTROLS,
  overlays: "",
  touchTarget: tokens().density.touchTargetMin,
  stretched: {
    ...tokens().control,
    from: 1280,
    panel: 640,
    panels: ".ant-drawer-content-wrapper, .ant-modal-content, [role='dialog'], .pf-panel-frame",
    exempt: STRETCH_EXEMPT,
    apart: APART_BLOCKS,
  },
  inField: [
    // the header search: the lens and the key hint over the input, the result list under it
    {
      box: ".pf-gsearch",
      field: ".pf-search",
      marks: ".pf-gsearch-icon, .pf-kbd",
      pop: ".pf-gsearch-pop",
    },
    // number fields, with and without a prefix or a suffix
    {
      box: `${NUMBER}-affix-wrapper, ${NUMBER}:not(${NUMBER}-affix-wrapper ${NUMBER})`,
      marks: `input${NUMBER}-input, ${NUMBER}-prefix, ${NUMBER}-suffix`,
    },
  ],
};

export const BASELINE_DIR = join(
  dirname(fileURLToPath(import.meta.url)),
  "..",
  "geometry-baseline",
);
export const GEOMETRY_ATTACHMENT = "geometry";
/** Names of listed tests that no longer exist, handed from the worker to the reporter. */
export const GONE_ATTACHMENT = "geometry-gone";
/** New violations of screens that never settled, for the reporter to warn about. */
export const UNSURE_ATTACHMENT = "geometry-unsure";

export const violationKey = (screen: string, rule: string, element: string): string =>
  `${screen} | ${rule} | ${element}`;

/** One measurement of what is on the screen now, at the current viewport. */
export async function readGeometry(page: Page): Promise<Geometry> {
  return page.evaluate(collectGeometry, PLATFORM_KIT);
}

const inFlight = new WeakMap<Page, Set<Request>>();

/**
 * Keeps the page's requests in flight (data, lazy chunks): a screen that still waits for them is not settled, however
 * still it looks — the router keeps the old screen while the next one loads. Called before the application opens
 * (`login`); the live event stream is not a request that ends and is left out.
 */
export function trackRequests(page: Page): void {
  if (inFlight.has(page)) return;
  const pending = new Set<Request>();
  inFlight.set(page, pending);
  page.on("request", (request) => {
    if (request.resourceType() !== "eventsource" && !/stream|events/.test(request.url())) {
      pending.add(request);
    }
  });
  page.on("requestfinished", (request) => pending.delete(request));
  page.on("requestfailed", (request) => pending.delete(request));
  // a new document drops what the old one was waiting for
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) {
      for (const request of pending) if (request.isNavigationRequest()) pending.delete(request);
    }
  });
}

const signature = (geometry: Geometry): string =>
  [
    geometry.screen,
    String(geometry.size),
    ...geometry.violations.map((v) => `${v.rule}|${v.element}`).sort(),
  ].join("\n");

/**
 * Geometry of the settled screen: loading marks are gone, fonts are in place and two readings in a row agree (the
 * same elements and the same violations).
 * The wait runs on the Node side, so a spec with a fake page clock does not hang here.
 */
export async function measureGeometry(page: Page): Promise<Geometry & { settled: boolean }> {
  const busy = page.locator(".ant-spin-spinning:visible, .ant-skeleton:visible");
  const loading = async (): Promise<boolean> =>
    (inFlight.get(page)?.size ?? 0) > 0 || (await busy.count()) > 0;
  // a spec that holds a request open on purpose is measured after the cap
  let settled = false;
  for (let attempt = 0; attempt < 20 && (await loading()); attempt += 1) {
    await page.waitForTimeout(100);
  }
  await page.evaluate(() =>
    (
      globalThis as unknown as { document: { fonts: { ready: Promise<unknown> } } }
    ).document.fonts.ready.then(() => null),
  );
  let last = await readGeometry(page);
  for (let attempt = 0; attempt < 10; attempt += 1) {
    await page.waitForTimeout(150);
    const next = await readGeometry(page);
    settled = signature(next) === signature(last);
    last = next;
    if (settled) break;
  }
  const waiting = await loading();
  if (!settled || waiting) {
    // measured all the same; the line tells which screen to suspect when a result looks random
    console.log(
      `geometry: «${last.screen}» measured unsettled (${waiting ? "still loading" : "readings differ"})`,
    );
  }
  return { ...last, settled: settled && !waiting };
}

/** `{ "<project> › <test title>": [violation key, …] }` — one file per spec, written by the reporter only. */
export type SpecBaseline = Record<string, string[]>;

let known: Set<string> | null = null;

/** Every violation already in the list, whichever test recorded it. */
export function knownViolations(): Set<string> {
  if (known) return known;
  known = new Set();
  if (!existsSync(BASELINE_DIR)) return known;
  for (const file of readdirSync(BASELINE_DIR)) {
    if (!file.endsWith(".json")) continue;
    const spec = JSON.parse(readFileSync(join(BASELINE_DIR, file), "utf8")) as SpecBaseline;
    for (const keys of Object.values(spec)) for (const key of keys) known.add(key);
  }
  return known;
}

export interface Assessment {
  /** every key found, for the list */
  keys: string[];
  /** new violations of a settled screen: the test fails */
  fresh: string[];
  /** new violations of a screen that never settled: only a warning, a half-drawn screen must not fail a run */
  unsure: string[];
}

/** Measures the screen and sorts what is not in the list. */
export async function assessScreen(page: Page): Promise<Assessment> {
  const { screen, violations, settled } = await measureGeometry(page);
  const list = knownViolations();
  const unlisted = violations
    .map((v) => ({ key: violationKey(screen, v.rule, v.element), detail: v.detail }))
    .filter(({ key }) => !list.has(key))
    .map(({ key, detail }) => `${key} (${detail})`);
  return {
    keys: violations.map((v) => violationKey(screen, v.rule, v.element)),
    fresh: settled ? unlisted : [],
    unsure: settled ? [] : unlisted,
  };
}

/**
 * The shared check of every screenshot point: a violation that is not in the list fails the test (softly, the walk goes
 * on). Entries the test no longer meets are reported by `geometry-reporter.ts`, which sees the whole test.
 */
export async function checkGeometry(page: Page, name: string): Promise<void> {
  const { keys, fresh, unsure } = await assessScreen(page);
  await test.info().attach(GEOMETRY_ATTACHMENT, {
    body: JSON.stringify(keys),
    contentType: "application/json",
  });
  if (process.env["GEOMETRY_UPDATE"]) return;
  if (unsure.length > 0) {
    await test.info().attach(UNSURE_ATTACHMENT, {
      body: JSON.stringify(unsure.map((line) => `«${name}»: ${line}`)),
      contentType: "application/json",
    });
  }
  expect
    .soft(fresh, `new layout violations at «${name}» (ui-standard.md, «Как стандарт проверяется»)`)
    .toEqual([]);
}
