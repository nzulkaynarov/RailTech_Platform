import { describe, expect, it } from "vitest";

import { ObjectKind } from "../api/generated/model/objectKind";
import i18n, { resources } from "./index";

function keys(obj: object, prefix = ""): string[] {
  return Object.entries(obj).flatMap(([k, v]) =>
    typeof v === "object" && v !== null ? keys(v as object, `${prefix}${k}.`) : [`${prefix}${k}`],
  );
}

describe("i18n", () => {
  it("defaults to Russian", () => {
    expect(i18n.language).toBe("ru");
    expect(i18n.t("app.title")).toBe("Платформа");
    expect(i18n.t("login.title", { ns: "shell" })).toBe("Вход в Платформу");
  });

  it.each([
    "common",
    "shell",
    "modules",
    "dictionary",
    "ui",
    "integrations",
    "company",
    "audit",
    "bus",
    "kb",
    "bot",
    "messages",
    "leads",
    "clients",
    "request",
    "documents",
    "letters",
    "calc",
    "profile",
    "quotes",
    "projects",
    "approvals",
    "catalog",
    "payments",
    "help",
    "articles",
    "legal",
    "signing",
    "imports",
    "zones",
    "capabilities",
    "stock",
  ] as const)("пространство %s: uz и en — те же ключи, что ru", (ns) => {
    for (const lng of ["uz", "en"] as const) {
      expect(keys(resources[lng][ns]).sort()).toEqual(keys(resources.ru[ns]).sort());
    }
  });

  it("СЦ-7: у каждого вида объекта есть kindName в ru, en и uz", () => {
    for (const lng of ["ru", "en", "uz"] as const) {
      for (const kind of Object.values(ObjectKind)) {
        const v = valueAt(resources[lng].shell, `notifications.kindName.${kind}`);
        expect(v, `${lng}:${kind}`).toEqual(expect.any(String));
        expect(v, `${lng}:${kind}`).not.toBe("");
      }
    }
  });

  it("нет пустых строк ни в одном языке", () => {
    for (const lng of ["ru", "uz", "en"] as const) {
      for (const ns of [
        "common",
        "shell",
        "modules",
        "dictionary",
        "ui",
        "integrations",
        "company",
        "audit",
        "bus",
        "kb",
        "bot",
        "messages",
        "leads",
        "clients",
        "request",
        "leads",
        "clients",
        "request",
        "documents",
        "letters",
        "calc",
        "profile",
        "quotes",
        "projects",
        "approvals",
        "catalog",
        "payments",
        "help",
        "articles",
        "signing",
        "zones",
      ] as const) {
        for (const key of keys(resources[lng][ns])) {
          const value = key
            .split(".")
            .reduce<unknown>(
              (acc, part) => (acc as Record<string, unknown>)[part],
              resources[lng][ns],
            );
          // Пустая подсказка значит «подсказки нет» (CONVENTIONS §2 п. 17)
          if (/(subtitle|[hH]int|[nN]ote$|\.lead$|\.text$|Text$|intro$)/.test(key)) continue;
          expect(value, `${lng}:${ns}:${key}`).not.toBe("");
        }
      }
    }
  });
});

/** Значение по пути `a.b.c` в пространстве имён. */
function valueAt(tree: object, path: string): unknown {
  return path
    .split(".")
    .reduce<unknown>((acc, part) => (acc as Record<string, unknown> | undefined)?.[part], tree);
}

/** Тексты экранов Настроек (CONVENTIONS §2 п. 17, S2; ресёрч 2026-11-02 «Настройки» §4.2). */
const SETTINGS_SUBTITLES = [
  "integrations:subtitle",
  "bot:subtitle",
  "company:subtitle",
  "modules:admin.setup.subtitle",
  "modules:admin.org.subtitle",
  "modules:admin.roles.subtitle",
  "articles:admin.subtitle",
  "audit:page.subtitle",
  "letters:settings.subtitle",
  "signing:subtitle",
  "zones:subtitle",
] as const;
const CARD_PURPOSES = [
  "erp",
  "telegram",
  "mail",
  "services",
  "models",
  "spend",
  "storage",
  "system",
] as const;
/** Слова, которых нет в текстах Настроек: названия систем и внутренности — не для сотрудника. */
const JARGON = /ансамбл|ansambl|ensemble|бэк-офис|back-?office|back-?ofis|orqa ofis|getMe|воркер/i;
const SYSTEMS = /\b(CRM|ERP|EDS)\b/;

describe("тексты Настроек коротко и без жаргона (S2)", () => {
  type Ns = keyof (typeof resources)["ru"];
  const at = (lng: "ru" | "uz" | "en", ref: string) => {
    const [ns = "", path = ""] = ref.split(":");
    return valueAt(resources[lng][ns as Ns], path);
  };

  it.each(["ru", "uz", "en"] as const)(
    "%s: подзаголовок ≤ 90 знаков, описание карточки ≤ 60, без CRM/ERP/EDS",
    (lng) => {
      for (const ref of SETTINGS_SUBTITLES) {
        const text = String(at(lng, ref));
        expect(text.length, `${lng}:${ref} «${text}»`).toBeLessThanOrEqual(90);
        expect(text, `${lng}:${ref}`).not.toMatch(SYSTEMS);
      }
      for (const card of CARD_PURPOSES) {
        const text = String(at(lng, `integrations:cards.${card}.purpose`));
        expect(text.length, `${lng}:cards.${card}.purpose «${text}»`).toBeLessThanOrEqual(60);
        expect(text, `${lng}:cards.${card}.purpose`).not.toMatch(SYSTEMS);
      }
    },
  );

  it.each(["ru", "uz", "en"] as const)(
    "%s: в Настройках нет «ансамбля», «бэк-офиса», getMe и «воркера»",
    (lng) => {
      const trees: [string, object][] = [
        ["integrations", resources[lng].integrations],
        ["bot", resources[lng].bot],
        ["company", resources[lng].company],
        ["modules.admin", resources[lng].modules.admin],
      ];
      for (const [name, tree] of trees) {
        for (const key of keys(tree)) {
          const text = valueAt(tree, key);
          if (typeof text === "string") expect(text, `${lng}:${name}.${key}`).not.toMatch(JARGON);
        }
      }
    },
  );
});

describe("склонения без скобок (СЦ-7)", () => {
  it.each([
    [1, "В заявке 1 строка."],
    [2, "В заявке 2 строки."],
    [5, "В заявке 5 строк."],
    [21, "В заявке 21 строка."],
  ])("заявка из %i строк: слово согласовано с числом", (count, start) => {
    const text = i18n.t("sheet.notStarted.textLines", { ns: "calc", count, lng: "ru" });
    expect(text.startsWith(start)).toBe(true);
    expect(text).not.toMatch(/\(и\)/);
  });
});
