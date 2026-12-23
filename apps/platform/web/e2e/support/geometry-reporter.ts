import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";

import type { Reporter, TestCase, TestResult } from "@playwright/test/reporter";

import {
  BASELINE_DIR,
  GEOMETRY_ATTACHMENT,
  GONE_ATTACHMENT,
  UNSURE_ATTACHMENT,
  type SpecBaseline,
} from "./geometry";

const UPDATE_HINT = "pnpm ui:geometry e2e/<spec>.spec.ts";

const specName = (file: string): string => basename(file).replace(/\.spec\.ts$/, "");
const testName = (test: TestCase): string => {
  const [, project = "", , ...titles] = test.titlePath();
  return `${project} › ${titles.join(" › ")}`;
};

function readSpec(spec: string): SpecBaseline {
  const path = join(BASELINE_DIR, `${spec}.json`);
  return existsSync(path) ? (JSON.parse(readFileSync(path, "utf8")) as SpecBaseline) : {};
}

// a warning, not a failure: whoever mends a screen must not turn another pull request red. Stdout of the runner itself:
// a line printed by a worker does not become an annotation.
function warn(head: string, lines: string[]): void {
  const message = `${head}\n  ${lines.join("\n  ")}`;
  console.log(process.env["CI"] ? `::warning::${message.replace(/\n/g, "%0A")}` : message);
}

/**
 * The list of layout violations only shrinks. A new violation fails its test (`checkGeometry`). An entry its test no
 * longer meets is a warning here, judged per test, so a shard needs nothing from the other shards; the update run
 * (`pnpm ui:geometry`) removes it. Entries of renamed or removed tests are named by `geometry-rules.spec.ts`.
 */
export default class GeometryReporter implements Reporter {
  private readonly seen = new Map<string, Map<string, Set<string>>>();

  private readonly gone: string[] = [];
  private readonly unsure: string[] = [];

  onTestEnd(test: TestCase, result: TestResult): void {
    for (const attachment of result.attachments) {
      if (attachment.name === GONE_ATTACHMENT && attachment.body) {
        this.gone.push(...(JSON.parse(attachment.body.toString()) as string[]));
      }
      if (attachment.name === UNSURE_ATTACHMENT && attachment.body) {
        this.unsure.push(...(JSON.parse(attachment.body.toString()) as string[]));
      }
    }
    if (result.status !== "passed") return;
    const keys = new Set<string>();
    for (const attachment of result.attachments) {
      if (attachment.name !== GEOMETRY_ATTACHMENT || !attachment.body) continue;
      for (const key of JSON.parse(attachment.body.toString()) as string[]) keys.add(key);
    }
    const spec = specName(test.location.file);
    const tests = this.seen.get(spec) ?? new Map<string, Set<string>>();
    tests.set(testName(test), keys);
    this.seen.set(spec, tests);
  }

  onEnd(): void {
    if (process.env["GEOMETRY_UPDATE"]) {
      this.write();
      return;
    }
    if (this.unsure.length > 0) {
      warn(
        "New layout violations on screens that never settled (not failing, check by eye)",
        this.unsure,
      );
    }
    if (this.gone.length > 0) {
      warn(
        "Layout list names tests that are gone. Clean it: pnpm ui:geometry e2e/geometry-rules.spec.ts",
        this.gone,
      );
    }
    const stale: string[] = [];
    for (const [spec, tests] of this.seen) {
      const listed = readSpec(spec);
      for (const [name, keys] of tests) {
        for (const key of listed[name] ?? []) {
          if (!keys.has(key)) stale.push(`${spec}: ${name}\n    ${key}`);
        }
      }
    }
    if (stale.length > 0) {
      warn(`Layout list has entries no longer met. Clean it: ${UPDATE_HINT}`, stale);
    }
  }

  private write(): void {
    mkdirSync(BASELINE_DIR, { recursive: true });
    for (const [spec, tests] of this.seen) {
      const listed = readSpec(spec);
      for (const [name, keys] of tests) {
        listed[name] = [...keys].sort();
      }
      const path = join(BASELINE_DIR, `${spec}.json`);
      const names = Object.keys(listed)
        .filter((name) => (listed[name] ?? []).length > 0)
        .sort();
      if (names.length === 0) rmSync(path, { force: true });
      else {
        const sorted = Object.fromEntries(names.map((name) => [name, listed[name]]));
        writeFileSync(path, `${JSON.stringify(sorted, null, 2)}\n`);
      }
    }
    // specs that no longer exist leave no list behind
    for (const file of readdirSync(BASELINE_DIR)) {
      const spec = join(BASELINE_DIR, "..", file.replace(/\.json$/, ".spec.ts"));
      if (!existsSync(spec)) rmSync(join(BASELINE_DIR, file));
    }
  }
}
