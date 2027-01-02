import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(__dirname, "..", "..");
const CLIPBOARD_HELPER = join("shared", "lib", "clipboard.ts");

function files(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "generated" ? [] : files(path);
    return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [path] : [];
  });
}

const writesClipboard = (text: string) =>
  /\.\s*writeText\b|clipboard\??\.\s*write\b|clipboard(?:\?\.)?\[\s*["']write|\{[^{}]*\bwriteText\b[^{}]*\}\s*=\s*(?:window\.)?navigator\.clipboard|execCommand\(\s*["']copy|from\s+["']copy-to-clipboard["']/.test(
    text,
  );

/** `downloadFile(…).catch(() => undefined)` / `.catch(noop)`: the press ends in nothing. */
const swallowsDownload = (text: string) =>
  /\bdownloadFile(?:WhenReady)?\([^;]*?\.catch\(\s*(?:noop\s*\)|(?:\(\s*\w*\s*\)|\w+)\s*=>\s*(?:undefined\b|null\b|void 0|\{\s*\}))/.test(
    text,
  );

/** `void downloadFile(…)` with no `.catch` at all: the refusal goes nowhere. */
function dropsDownload(text: string): boolean {
  for (const call of text.matchAll(/\bvoid\s+downloadFile(?:WhenReady)?\(/g)) {
    let depth = 1;
    let at = call.index + call[0].length;
    for (; at < text.length && depth > 0; at += 1) {
      if (text[at] === "(") depth += 1;
      else if (text[at] === ")") depth -= 1;
    }
    if (!text.slice(at).trimStart().startsWith(".catch(")) return true;
  }
  return false;
}

const sources = files(SRC).map((path) => ({
  path: relative(SRC, path),
  text: readFileSync(path, "utf8"),
}));

describe("a copy and a download never fail silently", () => {
  it("the clipboard is written only by shared/lib/clipboard", () => {
    const direct = sources
      .filter(({ path, text }) => path !== CLIPBOARD_HELPER && writesClipboard(text))
      .map(({ path }) => path);
    expect(direct, "use copyText / useCopyText from shared/lib").toEqual([]);
  });

  it("no download failure is swallowed", () => {
    const silent = sources
      .filter(({ text }) => swallowsDownload(text) || dropsDownload(text))
      .map(({ path }) => path);
    expect(silent, "use useFileDownload or show the error on the screen").toEqual([]);
  });

  it("catches the shapes it is meant to catch", () => {
    expect(writesClipboard("navigator.clipboard\n  .writeText(url)")).toBe(true);
    expect(writesClipboard("void navigator.clipboard?.writeText(url)")).toBe(true);
    expect(writesClipboard("const { writeText } = navigator.clipboard;")).toBe(true);
    expect(writesClipboard('navigator.clipboard["writeText"](url)')).toBe(true);
    expect(writesClipboard("navigator.clipboard.write(items)")).toBe(true);
    expect(dropsDownload("void downloadFile(url(id), name(a, b));")).toBe(true);
    expect(dropsDownload("void downloadFile(url(id), name).catch(report);")).toBe(false);
    expect(swallowsDownload("downloadFile(url, name).catch(noop);")).toBe(true);
    expect(
      swallowsDownload(
        'void downloadFile(url(id, { which: "a" }), `a`,\n).catch(() => undefined);',
      ),
    ).toBe(true);
    expect(swallowsDownload("downloadFile(url, name).catch(() => {});")).toBe(true);
    expect(swallowsDownload("downloadFile(url, name).catch(() => {\n  setError(text);\n});")).toBe(
      false,
    );
  });
});
