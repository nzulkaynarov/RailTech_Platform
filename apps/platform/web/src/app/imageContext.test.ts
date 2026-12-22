import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * The web image is built from apps/platform/web only (Dockerfile): `tsc -b` there does not see
 * packages/. A static import that leaves this folder passes locally and breaks the image, so
 * shared files are read at run time in tests (`readFileSync`) or generated into src.
 */
const ROOT = resolve(import.meta.dirname, "../..");
const IMPORT = /(?:from\s+|import\s+|import\()\s*["'](\.{1,2}\/[^"']+)["']/g;

function outside(file: string, text: string): string[] {
  return [...text.matchAll(IMPORT)]
    .map((m) => m[1] ?? "")
    .filter((spec) => relative(ROOT, resolve(dirname(file), spec)).startsWith(".."));
}

describe("образ web собирается без packages/", () => {
  it("правило видит импорт наружу и не трогает импорт внутри", () => {
    const file = join(ROOT, "src/app/x.test.ts");
    // Assembled from parts so that this file does not match its own rule.
    const statement = (spec: string) => ["import v from", JSON.stringify(spec)].join(" ");
    expect(outside(file, statement("../../../../../packages/contracts/v.json"))).toHaveLength(1);
    expect(outside(file, statement("../shared/i18n"))).toEqual([]);
  });

  it("ни один файл src не импортирует файлы снаружи apps/platform/web", () => {
    const found = readdirSync(join(ROOT, "src"), { recursive: true, encoding: "utf8" })
      .filter((name) => /\.tsx?$/.test(name))
      .flatMap((name) => {
        const file = join(ROOT, "src", name);
        return outside(file, readFileSync(file, "utf8")).map((spec) => `${name}: ${spec}`);
      });
    expect(found).toEqual([]);
  });
});
