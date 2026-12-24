import { readFileSync } from 'node:fs';

import type { Kit } from '../../../platform/web/e2e/support/geometry.browser';

const tokens = JSON.parse(
  readFileSync(new URL('../../../../packages/ui-tokens/tokens.json', import.meta.url), 'utf8'),
) as { density: { touchTargetMin: number } };

/** What the shared rules need to know about the Cabinet (shadcn and Radix). */
export const CABINET_KIT: Kit = {
  groups: [
    { selector: '[role="tablist"]', reason: 'tab bar' },
    { selector: '[data-slot="select-trigger"]', reason: "the selector's own marks" },
  ],
  overlays: "[data-slot='dialog-content'], [data-slot='sheet-content']",
  card: "[data-slot='card']",
  cardHead: "[data-slot='card-header']",
  touchTarget: tokens.density.touchTargetMin,
};
