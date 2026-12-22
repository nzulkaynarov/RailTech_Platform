import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";

import type { FullResult, Reporter, TestCase, TestResult } from "@playwright/test/reporter";

import { BASELINE_DIR, GEOMETRY_ATTACHMENT, type SpecBaseline } from "./geometry";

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

/**
 * The list of layout violations only shrinks. Stale entries are judged per test, so a shard needs nothing from the
 * other shards: an entry of a test that ran and passed, but that the test no longer meets, is red. Entries of a test
 * that is gone (renamed or removed) never run — `geometry-rules.spec.ts` compares the list with all the test titles.
 */
export default class GeometryReporter implements Reporter {
  private readonly seen = new Map<string, Map<string, Set<string>>>();

  onTestEnd(test: TestCase, result: TestResult): void {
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

  onEnd(result: FullResult): Promise<{ status: FullResult["status"] } | undefined> {
    if (process.env["GEOMETRY_UPDATE"]) {
      this.write();
      return Promise.resolve(undefined);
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
    if (stale.length === 0) return Promise.resolve(undefined);
    const message =
      `Layout list is stale: fixed or gone entries are still in e2e/geometry-baseline. Rewrite it: ${UPDATE_HINT}\n  ` +
      stale.join("\n  ");
    console.error(process.env["CI"] ? `::error::${message.replace(/\n/g, "%0A")}` : message);
    return Promise.resolve({ status: result.status === "passed" ? "failed" : result.status });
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
