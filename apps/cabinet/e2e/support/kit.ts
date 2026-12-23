import type { Kit } from '../../../platform/web/e2e/support/geometry.browser';

/** What the shared rules need to know about the Cabinet (shadcn and Radix). */
export const CABINET_KIT: Kit = {
  groups: [
    { selector: '[role="tablist"]', reason: 'tab bar' },
    { selector: '[data-slot="select-trigger"]', reason: "the selector's own marks" },
  ],
  overlays: "[data-slot='dialog-content'], [data-slot='sheet-content']",
  card: "[data-slot='card']",
  cardHead: "[data-slot='card-header']",
};
