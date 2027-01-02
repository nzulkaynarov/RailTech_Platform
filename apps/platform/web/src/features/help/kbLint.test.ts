import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { lintArticle } from "../../../scripts/kb-lint.mjs";

const dir = join(__dirname, "../../generated/help-articles");

describe("kb-sync: an article uses only markup the reader draws", () => {
  it("names the line of every unsupported construct", () => {
    const fixture = [
      "---",
      "title: Fixture",
      "---",
      "## Fine",
      "- *italic* and **bold** and `a_b`",
      "   - nested",
      "",
      "# Too big",
      "[a link](https://example.test)",
      "> a quote",
      "<b>html</b>",
      "_under_",
    ].join("\n");
    expect(lintArticle("f.md", fixture).map((p) => p.split(":")[1])).toEqual([
      "8",
      "9",
      "10",
      "11",
      "12",
    ]);
  });

  it("the articles of the build are clean", () => {
    const files = [dir, join(dir, "changelog")].flatMap((folder) =>
      readdirSync(folder)
        .filter((file) => file.endsWith(".md"))
        .map((file) => join(folder, file)),
    );
    expect(files.flatMap((file) => lintArticle(file, readFileSync(file, "utf8")))).toEqual([]);
  });
});
