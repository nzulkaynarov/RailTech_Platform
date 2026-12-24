import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { basename, join } from 'node:path';

import type { Reporter, TestCase, TestResult } from '@playwright/test/reporter';

import { BASELINE_DIR, GEOMETRY_ATTACHMENT, type SpecBaseline } from './geometry';

const UPDATE_HINT = 'GEOMETRY_UPDATE=1 npm run test:e2e:layout';

function readSpec(path: string): SpecBaseline {
  return existsSync(path) ? (JSON.parse(readFileSync(path, 'utf8')) as SpecBaseline) : {};
}

/**
 * The list of layout violations only shrinks. A new violation fails its test (`checkGeometry`); an entry its test no
 * longer meets is a warning here, and the update run removes it. The number of entries is a ratchet
 * (`cabinet-geometry-violations`, scripts/ratchets).
 */
export default class GeometryReporter implements Reporter {
  private readonly seen = new Map<string, Map<string, Set<string>>>();

  onTestEnd(test: TestCase, result: TestResult): void {
    if (result.status !== 'passed') return;
    const keys = new Set<string>();
    for (const attachment of result.attachments) {
      if (attachment.name !== GEOMETRY_ATTACHMENT || !attachment.body) continue;
      for (const key of JSON.parse(attachment.body.toString()) as string[]) keys.add(key);
    }
    const spec = basename(test.location.file).replace(/\.spec\.ts$/, '');
    const [, project = '', , ...titles] = test.titlePath();
    const tests = this.seen.get(spec) ?? new Map<string, Set<string>>();
    tests.set(`${project} › ${titles.join(' › ')}`, keys);
    this.seen.set(spec, tests);
  }

  onEnd(): void {
    const update = Boolean(process.env.GEOMETRY_UPDATE);
    const stale: string[] = [];
    for (const [spec, tests] of this.seen) {
      const path = join(BASELINE_DIR, `${spec}.json`);
      const listed = readSpec(path);
      for (const [name, keys] of tests) {
        if (update) listed[name] = [...keys].sort();
        else for (const key of listed[name] ?? []) if (!keys.has(key)) stale.push(`${spec}: ${name}\n    ${key}`);
      }
      if (!update) continue;
      const names = Object.keys(listed).filter((name) => (listed[name] ?? []).length > 0);
      if (names.length === 0) rmSync(path, { force: true });
      else {
        mkdirSync(BASELINE_DIR, { recursive: true });
        const sorted = Object.fromEntries(names.sort().map((name) => [name, listed[name]]));
        writeFileSync(path, `${JSON.stringify(sorted, null, 2)}\n`);
      }
    }
    if (stale.length === 0) return;
    const message = `Layout list has entries no longer met. Clean it: ${UPDATE_HINT}\n  ${stale.join('\n  ')}`;
    console.log(process.env.CI ? `::warning::${message.replace(/\n/g, '%0A')}` : message);
  }
}
