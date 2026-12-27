import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { employeeErrorText } from "../../entities/employee/errors";
import { busErrorText } from "../../modules/admin/bus/format";
import { integrationErrorText } from "../../modules/admin/integrations/errors";
import { reasonText } from "../../modules/eds/documents/errors";
import { catalogErrorText } from "../../modules/erp/catalog/errors";
import { companyErrorText } from "../../modules/admin/company/errors";
import i18n from "../i18n";
import en from "../i18n/en/common.json";
import ru from "../i18n/ru/common.json";
import uz from "../i18n/uz/common.json";
import { actionReason, codeText } from "./actionError";
import { ApiError } from "./errors";

const LANGS = ["ru", "uz", "en"] as const;
const SECTIONS: Record<(typeof LANGS)[number], Record<string, string>> = {
  ru: ru.actionError,
  uz: uz.actionError,
  en: en.actionError,
};
/** Шаблоны фраз по статусу ответа, а не тексты кодов. */
const GENERIC = new Set([
  "failed",
  "unknown",
  "unavailable",
  "payload",
  "forbidden",
  "conflict",
  "forbiddenPart",
]);
const CODES = Object.keys(ru.actionError).filter((key) => !GENERIC.has(key));

const fixed = (lng: string) =>
  i18n.getFixedT(lng, "common") as unknown as Parameters<typeof actionReason>[0];

/** Словарь должностей сторожа текстов; `\b` и `\w` JS кириллицу не видят — заменены на юникодные. */
function jobTitles(lang: string): RegExp[] {
  const list = readFileSync(
    resolve(process.cwd(), "../../../scripts/copy_guard/wordlists/jobtitle.tsv"),
    "utf8",
  );
  return list
    .split("\n")
    .filter((line) => line !== "" && !line.startsWith("#"))
    .map((line) => line.split("\t"))
    .filter((cells) => cells[2] === lang && cells[1] === "M")
    .map((cells) => {
      const source = (cells[0] ?? "")
        .replaceAll("\\b(", "(?<![\\p{L}])(")
        .replaceAll("\\b", "(?![\\p{L}])")
        .replaceAll("\\w", "[\\p{L}\\p{N}_]");
      return new RegExp(source, "iu");
    });
}

// WAY-OUT, WAY-1: у каждого кода отказа есть текст на трёх языках; код сырым на экран не выходит
describe("тексты кодов отказа", () => {
  it("каждый ключ русского раздела отказов есть в узбекском и английском", () => {
    for (const lang of ["uz", "en"] as const) {
      const missing = Object.keys(SECTIONS.ru).filter((key) => !SECTIONS[lang][key]?.trim());
      expect(missing, lang).toEqual([]);
    }
  });

  it("ни один текст отказа не называет должность", () => {
    for (const lang of LANGS) {
      const patterns = jobTitles(lang);
      expect(patterns.length, lang).toBeGreaterThan(0);
      const named = Object.entries(SECTIONS[lang]).filter(([, text]) =>
        patterns.some((pattern) => pattern.test(text)),
      );
      expect(named, lang).toEqual([]);
    }
  });

  it("ни один узбекский текст не пишется старой латиницей или буквами ñ и ä", () => {
    const old = Object.entries(SECTIONS.uz).filter(([, text]) =>
      /[ñä]|[og][ʻʼ'‘’]|sh|ch/iu.test(text.replace(/\{\{\w+\}\}/g, "")),
    );
    expect(old).toEqual([]);
  });

  for (const lng of LANGS) {
    it(`${lng}: известный код — свой текст, и из подкода, и из кода бэкенда`, () => {
      const t = fixed(lng);
      for (const code of CODES) {
        for (const details of [{ reason: code }, { backend_code: code.toUpperCase() }]) {
          const shown = actionReason(t, new ApiError(409, "CONFLICT", "x", "erp", details), "ui");
          expect(shown, code).not.toBe("");
          expect(shown.toLowerCase(), code).not.toContain(code);
          expect(shown, code).toBe(codeText(t, new ApiError(409, "CONFLICT", "x", "erp", details)));
        }
      }
    });
  }

  it("отказ ERP только с кодом бэкенда говорит причину и называет тех, кто может", () => {
    const refused = new ApiError(403, "FORBIDDEN", "x", "erp", {
      backend_code: "NOT_COMPANY_OWNER",
    });
    refused.whoCan = [{ name: "Анна Каримова" }];
    const shown = actionReason(fixed("ru"), refused, "ui");
    expect(shown).toContain(ru.actionError.not_company_owner);
    expect(shown).toContain("Анна Каримова");
    expect(shown).not.toContain(ru.actionWhere.not_company_owner);
  });

  it("экраны со своим разбором (компания, каталог) берут тот же общий текст", () => {
    const t = fixed("ru");
    const refused = new ApiError(403, "FORBIDDEN", "x", "erp", {
      backend_code: "SETTINGS_EDIT_REQUIRED",
    });
    expect(companyErrorText(t, refused)).toBe(
      `${ru.actionError.settings_edit_required} ${ru.actionWhere.settings_edit_required}`,
    );
    const taken = new ApiError(409, "CONFLICT", "x", "erp", { backend_code: "COMPANY_EXISTS" });
    expect(catalogErrorText(t, taken)).toBe(ru.actionError.company_exists);
  });

  // тело ответа BFF на занятую почту сотрудника (`clients/crm_users.py`): названный код решает первым
  it("названный код ответа не подменяется подкодом", () => {
    const t = fixed("ru");
    const taken = new ApiError(409, "EMAIL_EXISTS", "x", "crm", {
      backend_status: 409,
      backend_code: "CONFLICT",
      reason: "email_taken",
    });
    expect(codeText(t, taken)).toBeNull();
    const modules = i18n.getFixedT("ru");
    for (const text of [
      employeeErrorText(modules, taken),
      busErrorText(modules, taken),
      companyErrorText(modules, taken),
      catalogErrorText(modules, taken),
      integrationErrorText(modules, taken),
      reasonText(modules, taken),
      actionReason(t, taken, "ui"),
    ]) {
      expect(text).not.toBe(ru.actionError.email_taken);
    }
    expect(employeeErrorText(modules, taken)).toBe(
      i18n.t("modules:admin.org.errors.EMAIL_EXISTS", { lng: "ru" }),
    );
    // тот же подкод внутри общего 409 (контакт клиента) по-прежнему говорит своё
    const contact = new ApiError(409, "CONFLICT", "x", "crm", { reason: "email_taken" });
    expect(codeText(t, contact)).toBe(ru.actionError.email_taken);
  });
});
