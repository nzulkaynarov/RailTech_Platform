import type { QuoteTemplateParams } from "../../../shared/api/generated/model";

/** TEMPLATES-QUOTE-KIND: у вида «КП» текст — абзацы простым текстом; в шаблоне он хранится как `<p>…</p>`. */
export const QUOTE_LANGUAGES = ["ru", "uz", "en"] as const;
export type QuoteLanguage = (typeof QUOTE_LANGUAGES)[number];

/** Значения по умолчанию вида: те же, что подставляет ERP, когда параметра в шаблоне нет. */
export const QUOTE_PARAM_DEFAULTS: Required<QuoteTemplateParams> = {
  show_cover: true,
  print_own_article: false,
  sign_place: false,
};
export const QUOTE_PARAM_KEYS = Object.keys(QUOTE_PARAM_DEFAULTS) as (keyof QuoteTemplateParams)[];

const ENTITIES: Record<string, string> = {
  "&amp;": "&",
  "&lt;": "<",
  "&gt;": ">",
  "&quot;": '"',
  "&#x27;": "'",
  "&#39;": "'",
  "&nbsp;": " ",
};

/** `<p>a</p><p>b</p>` → «a\nb»: абзацы — строки, прочая разметка отбрасывается. */
export function htmlToLines(html: string): string {
  return html
    .replace(/<\/p>\s*/gi, "\n")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<[^>]+>/g, "")
    .replace(/&(?:amp|lt|gt|quot|nbsp|#x27|#39);/g, (entity) => ENTITIES[entity] ?? entity)
    .replace(/\n{2,}/g, "\n")
    .trim();
}

const ESCAPES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;" };

/** «a\nb» → `<p>a</p><p>b</p>`: пустые строки пропускаются, знаки разметки экранируются. */
export function linesToHtml(text: string): string {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "")
    .map((line) => `<p>${line.replace(/[&<>]/g, (char) => ESCAPES[char] ?? char)}</p>`)
    .join("");
}

export function quoteParams(
  raw: QuoteTemplateParams | null | undefined,
): Required<QuoteTemplateParams> {
  return { ...QUOTE_PARAM_DEFAULTS, ...(raw ?? {}) };
}
