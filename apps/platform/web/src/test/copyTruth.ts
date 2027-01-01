/**
 * Сторож «на экране только правда» (COPY-TRUE-1): два признака, по которым текст врёт человеку и которые машина видит сама.
 * 1. Вместо слов виден ключ словаря (`legacy.section.dictionary`): ключа нет, i18next показал его как есть.
 * 2. Пустой список зовёт на вкладку («на вкладке «Новые»»), которой на этом экране нет.
 */
const bundles = import.meta.glob<Record<string, unknown>>("../shared/i18n/ru/*.json", {
  eager: true,
  import: "default",
});

/** Первые части настоящих ключей: так путь ключа не путается с адресом сайта или именем файла. */
const ROOTS = new Set(
  Object.entries(bundles).flatMap(([file, dictionary]) => [
    file.slice(file.lastIndexOf("/") + 1, -".json".length),
    ...Object.keys(dictionary),
  ]),
);

export function isRawKey(text: string): boolean {
  const match = /^(?:[a-z][\w-]*:)?([a-z][\w-]*)(?:\.[\w-]+)+$/i.exec(text.trim());
  return match !== null && ROOTS.has(match[1] ?? "");
}

/** Ключи словаря среди видимых строк (текст, подписи для скринридера, подсказки полей). Подсказки `title` — не сюда. */
export function rawKeys(root: HTMLElement = document.body): string[] {
  const found: string[] = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    // «Откуда» склеивает два слова через « · » — проверяется каждая часть
    for (const part of (node.textContent ?? "").split(" · "))
      if (isRawKey(part)) found.push(part.trim());
  }
  for (const element of root.querySelectorAll("[aria-label], [placeholder]")) {
    for (const name of ["aria-label", "placeholder"]) {
      const value = element.getAttribute(name);
      if (value && isRawKey(value)) found.push(value);
    }
  }
  return found;
}

// Вкладку называют по-разному: «на вкладке «Новые»», «из «Новых»», «в «Новых»» — ловится любое из этих вхождений
const REFERENCES: Record<"ru" | "uz" | "en", RegExp> = {
  ru: /(?<![\p{L}])(?:из|в|во|на|к|ко)\s+(?:(?:вкладк|списк|раздел)\p{L}*\s+)?«([^»]+)»/giu,
  uz: /«([^»]+)»(?:\s*(?:yorli|varaq|varag|bölim|röyxat)\p{L}*|-?(?:da|dan|ga)(?![\p{L}]))/giu,
  en: /(?:“([^”]+)”\s+tab\b|\b(?:in|on|from|under|to)\s+(?:the\s+)?“([^”]+)”)/giu,
};

/** Вкладки, на которые ссылается текст, но которых нет среди `tabs` (названия — без счётчика). */
export function unknownTabs(
  text: string,
  tabs: readonly string[],
  language: "ru" | "uz" | "en" = "ru",
): string[] {
  const known = new Set(tabs.map((name) => name.replace(/(?:\s*·)?\s*\d+$/, "").trim()));
  return [...text.matchAll(REFERENCES[language])]
    .map((match) => match[1] ?? match[2] ?? "")
    .filter((name) => !known.has(name));
}

/** «Сбросьте фильтры» на трёх языках: так можно сказать только там, где фильтр и вправду стоит. */
export const RESET_FILTERS =
  /(?:сброс|очист|снимите|уберите)\p{L}*[^.]{0,20}фильтр|(?:reset|clear|remove)[^.]{0,20}filter|filtr\p{L}*[^.]{0,30}(?:tozal|bekor|olib|öçir)/iu;

/** Строка словаря ровно этого языка: без подстановки русского вместо отсутствующей (`i18n.exists` её не заметит). */
export function ownWord(dictionary: unknown, key: string): string | undefined {
  let node = dictionary;
  for (const part of key.split("."))
    node = node && typeof node === "object" ? (node as Record<string, unknown>)[part] : undefined;
  return typeof node === "string" ? node : undefined;
}
