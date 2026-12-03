import { describe, expect, it } from "vitest";

import en from "../../../shared/i18n/en/imports.json";
import ru from "../../../shared/i18n/ru/imports.json";
import uz from "../../../shared/i18n/uz/imports.json";

/** Типы, которые ERP подтверждает применением (`erp.import.applied.type_code`), и коды отказа чтения прежнего входа. */
const CONFIRMED_TYPES = ["price_list", "request"];
const LEGACY_REASONS = [
  "name_column_not_found",
  "ai_extract_failed",
  "ai_extract_empty",
  "ai_disabled",
  "ai_budget_exceeded",
  "file_type_unsupported",
  "request_text_empty",
];

/** Отказы окна проверки по `details.reason` (BFF `_REFUSALS`): одно отображение «код → слова» на все три языка. */
const REFUSAL_REASONS = [
  "SUPPLIER_REQUIRED",
  "counterparty_required",
  "unit_required",
  "no_rows",
  "import_closed",
  "import_parsing",
  "apply_not_supported",
  "company_not_found",
  "contact_not_found",
  "cancel_not_supported",
];

describe("словарь импортов: ru / uz / en", () => {
  for (const [lng, dict] of [
    ["ru", ru],
    ["uz", uz],
    ["en", en],
  ] as const) {
    it(`${lng}: подтверждаемые типы и причины отказа прежнего входа названы словами`, () => {
      for (const code of CONFIRMED_TYPES) expect(dict.types, code).toHaveProperty(code);
      for (const code of LEGACY_REASONS) expect(dict.reason, code).toHaveProperty(code);
    });
    it(`${lng}: каждый отказ ERP окна проверки (в том числе заявки) назван словами`, () => {
      for (const code of REFUSAL_REASONS) expect(dict.errors, code).toHaveProperty(code);
    });
  }
});
