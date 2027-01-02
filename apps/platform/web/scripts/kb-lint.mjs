// Markdown an article may use is what `src/features/help/Markdown.tsx` draws: `##`, `###`, paragraphs, lists (nested,
// wrapped), tables, **bold**, *italic*, `code`. Anything else would reach the reader as raw signs, so kb-sync fails on it.
const UNSUPPORTED = [
  [/^#(?!#)\s/, "a level 1 heading (the title comes from the front matter)"],
  [/^#{4,}\s/, "a heading below ###"],
  [/!\[/, "an image"],
  [/\[[^\]]*\]\([^)]*\)/, "a link"],
  [/^\s*>/, "a quote"],
  [/^\s*```/, "a code fence"],
  [/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/, "a horizontal rule"],
  [/<\/?[a-zA-Z][^>]*>/, "HTML"],
  [/(?<![\p{L}\d])_[^_\s][^_]*_(?![\p{L}\d])/u, "underscore emphasis (use *text*)"],
  [/~~/, "strikethrough"],
];

/** Every unsupported construct of one article as `name:line: what`. */
export function lintArticle(name, source) {
  const body = source.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, (head) =>
    head.replace(/[^\n]/g, ""),
  );
  const problems = [];
  body.split("\n").forEach((line, index) => {
    const text = line.replace(/`[^`]*`/g, "code");
    for (const [pattern, what] of UNSUPPORTED) {
      if (pattern.test(text)) problems.push(`${name}:${String(index + 1)}: ${what}`);
    }
  });
  return problems;
}
