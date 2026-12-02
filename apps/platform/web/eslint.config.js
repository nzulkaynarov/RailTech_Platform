import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import globals from "globals";
import tseslint from "typescript-eslint";

import rtUi from "./ui-guards/eslint-plugin.mjs";

// Ключи кэша — только сгенерированные orval (`get…QueryKey`), как в CRM (ADR-0021): ручной массив
// молча не совпадёт с ключом хука.
const QUERY_KEY_METHODS = [
  "invalidateQueries",
  "refetchQueries",
  "cancelQueries",
  "removeQueries",
  "resetQueries",
  "setQueriesData",
  "getQueriesData",
  "fetchQuery",
  "prefetchQuery",
  "ensureQueryData",
  "query",
].join("|");
// Один просмотр документа (ПРОСМ-1): pdf.js импортируется только внутри `shared/ui/DocumentViewer`.
const PDFJS_MESSAGE =
  "pdf.js — только внутри shared/ui/DocumentViewer; в экранах — DocumentViewer / PdfViewer.";
const PDFJS_PATTERN = { group: ["pdfjs-dist", "pdfjs-dist/*"], message: PDFJS_MESSAGE };
const LITERAL_KEY_MESSAGE = "Ключ кэша — сгенерированный orval (get…QueryKey), не массив-литерал.";

const QUERY_KEY_RULES = [
  {
    selector: `CallExpression[callee.property.name=/^(${QUERY_KEY_METHODS})$/] > ObjectExpression > Property[key.name="queryKey"] > ArrayExpression.value`,
    message: LITERAL_KEY_MESSAGE,
  },
  {
    selector: `CallExpression[callee.name=/^(useQuery|useSuspenseQuery|useInfiniteQuery)$/] > ObjectExpression > Property[key.name="queryKey"] > ArrayExpression.value`,
    message: LITERAL_KEY_MESSAGE,
  },
  {
    selector: `CallExpression[callee.property.name=/^(setQueryData|getQueryData|getQueryState)$/][arguments.0.type="ArrayExpression"]`,
    message: LITERAL_KEY_MESSAGE,
  },
];

// Системных полей браузера в экранах нет (UX-2a, platform-frontend.md §5): дата `mm/dd/yyyy`, «Choose Files» и родной
// `select` выбиваются из русского интерфейса. Исключение — сами `shared/ui/DateField` и `shared/ui/FileField`.
const NATIVE_FIELD_TYPES = "/^(date|datetime-local|file)$/";
const NATIVE_FIELD_RULES = [
  {
    selector: 'JSXOpeningElement[name.name="select"]',
    message:
      "Родной <select> запрещён: antd Select с подписью label for (поиск — если вариантов больше 7).",
  },
  {
    selector: `JSXOpeningElement[name.name=/^(input|Input)$/] > JSXAttribute[name.name="type"][value.value=${NATIVE_FIELD_TYPES}]`,
    message:
      "Системное поле даты или файла запрещено: DateField / DateRangeField (shared/ui/DateField) или FileField / FilePicker (shared/ui/FileField).",
  },
];

// Деньги и статусы — одно правило в `shared` (UX-2b, platform-frontend.md §5). Модуль не подменяет `UZS` на «сум» и не пишет
// код валюты в подпись: это делают `formatMoney`/`MoneyText`/`currencyLabel`; код валюты компании в данных — `HOME_CURRENCY`.
// Цвет статуса модуль не выбирает: `<StatusTag kind status>` берёт его из единственной карты `STATUS_TONE`; `tone` — только
// литерал для флагов без статуса (срочно, просрочено, только чтение).
const MONEY_STATUS_RULES = [
  {
    selector: "Literal[value=/^UZS$/i]",
    message:
      'Литерал "UZS" в модуле запрещён: подпись «сум» делает formatMoney / MoneyText / currencyLabel (shared/lib/money), код валюты компании — HOME_CURRENCY.',
  },
  {
    selector: "TemplateElement[value.raw=/\\bUZS\\b/i], JSXText[value=/\\bUZS\\b/i]",
    message:
      "«UZS» в подписи запрещён: валюту подписывает formatMoney / MoneyText / currencyLabel.",
  },
  {
    selector:
      "ImportDeclaration[source.value=/shared\\/lib\\/statuses$/] > ImportSpecifier[imported.name=/^(StatusTone|TONE_STYLE|STATUS_TONES|MEANING_TONE)$/]",
    message:
      "Локальная карта цветов статусов запрещена: вид и код в STATUS_TONE (shared/lib/statuses), тег — <StatusTag kind status>, значок — statusStyle().",
  },
  {
    selector: 'JSXAttribute[name.name="tone"] > JSXExpressionContainer',
    message:
      "Вычисляемый цвет статуса запрещён: <StatusTag kind status> (карта STATUS_TONE в shared/lib/statuses); tone — только литерал для флага без статуса.",
  },
  {
    selector: 'JSXOpeningElement[name.name="Tag"] > JSXAttribute[name.name="color"]',
    message: "Цветной antd Tag в модуле запрещён: StatusTag (shared/ui) — цвет из STATUS_TONE.",
  },
];

// НАСТ-П1 (аудит Настроек §7, сторож 1): слово состояния службы модуль не пишет сам. «Работает» приходит из ответа BFF
// (`fact` карточки) и показывается только через `<StatusStrip fact>`; литерал состояния у статуса интеграции — запрещён.
const INTEGRATION_STATUS_RULES = [
  {
    selector:
      'JSXOpeningElement[name.name="StatusTag"]:has(JSXAttribute[name.name="kind"][value.value="integration"]) > JSXAttribute[name.name="status"][value.type="Literal"]',
    message:
      "Состояние интеграции литералом запрещено: слово приходит из `fact` ответа BFF — <StatusStrip fact scope> (shared/ui, НАСТ-П1).",
  },
  {
    selector:
      'JSXOpeningElement[name.name="StatusTag"]:has(JSXAttribute[name.name="kind"][value.value="integration"]) > JSXAttribute[name.name="status"] > JSXExpressionContainer > Literal',
    message:
      "Состояние интеграции литералом запрещено: слово приходит из `fact` ответа BFF — <StatusStrip fact scope> (shared/ui, НАСТ-П1).",
  },
  {
    selector:
      'JSXOpeningElement[name.name="LevelTag"] > JSXAttribute[name.name="level"][value.type="Literal"]',
    message:
      "Уровень литералом запрещён: <LevelTag level> берёт его из ответа сервера; постоянных «Работает» и «Сбой» в разметке нет (НАСТ-П1).",
  },
];

export default tseslint.config(
  {
    ignores: ["dist", "coverage", "playwright-report", "test-results", "src/shared/api/generated"],
  },
  {
    files: ["**/*.{ts,tsx}"],
    extends: [js.configs.recommended, ...tseslint.configs.strictTypeChecked],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
      },
    },
    plugins: {
      "react-hooks": reactHooks,
      "react-refresh": reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
      "no-restricted-syntax": ["error", ...QUERY_KEY_RULES],
    },
  },
  {
    files: ["src/shared/**/*.tsx", "src/app/**/*.tsx", "src/dev/**/*.tsx"],
    ignores: ["src/shared/ui/DateField.tsx", "src/shared/ui/FileField.tsx"],
    rules: {
      "no-restricted-syntax": ["error", ...QUERY_KEY_RULES, ...NATIVE_FIELD_RULES],
    },
  },
  {
    files: [
      "src/modules/**/*.{ts,tsx}",
      "src/features/**/*.{ts,tsx}",
      "src/entities/**/*.{ts,tsx}",
    ],
    ignores: ["**/*.test.{ts,tsx}"],
    rules: {
      "no-restricted-syntax": [
        "error",
        ...QUERY_KEY_RULES,
        ...NATIVE_FIELD_RULES,
        ...MONEY_STATUS_RULES,
      ],
    },
  },
  {
    files: ["src/modules/admin/**/*.{ts,tsx}"],
    ignores: ["**/*.test.{ts,tsx}"],
    rules: {
      "no-restricted-syntax": [
        "error",
        ...QUERY_KEY_RULES,
        ...NATIVE_FIELD_RULES,
        ...MONEY_STATUS_RULES,
        ...INTEGRATION_STATUS_RULES,
      ],
    },
  },
  {
    files: ["src/modules/**/*.test.tsx", "src/features/**/*.test.tsx"],
    rules: {
      "no-restricted-syntax": ["error", ...QUERY_KEY_RULES, ...NATIVE_FIELD_RULES],
    },
  },
  {
    // Стандарт интерфейса §5: один набор значков — Lucide через `shared/ui/lucide`; значки внутри компонентов AntD — его.
    files: ["src/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [PDFJS_PATTERN],
          paths: [
            {
              name: "@ant-design/icons",
              message: "Значки — из shared/ui/lucide (стандарт интерфейса §5).",
            },
            {
              name: "lucide-react",
              message: "Значки — из shared/ui/lucide: там заданы размер 16 и линия 1,75.",
            },
          ],
        },
      ],
    },
  },
  {
    // Стандарт интерфейса §6: окно по центру в модулях — только общий `Dialog` (448, подтверждение и 1–3 поля), форма
    // длиннее — `FormSheet`; вопрос подтверждения — `useConfirmAction` (shared/ui), не `modal.confirm`.
    files: ["src/modules/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [PDFJS_PATTERN],
          paths: [
            {
              name: "@ant-design/icons",
              message: "Значки — из shared/ui/lucide (стандарт интерфейса §5).",
            },
            {
              name: "lucide-react",
              message: "Значки — из shared/ui/lucide: там заданы размер 16 и линия 1,75.",
            },
            {
              name: "antd",
              importNames: ["Modal"],
              message:
                "Окно по центру — shared/ui/Dialog (448, 1–3 поля), форма длиннее — shared/ui/FormSheet (стандарт интерфейса §6).",
            },
          ],
        },
      ],
    },
  },
  {
    // ЕВ-1а: сырые Drawer / Modal / Popconfirm / Table / Spin, `<table>` и `modal.confirm()` в коде модулей — только из
    // списка `ui-guards/allowlist.json` (путь и причина); список только уменьшается (src/test/uiGuards.test.ts).
    files: [
      "src/modules/**/*.{ts,tsx}",
      "src/features/**/*.{ts,tsx}",
      "src/entities/**/*.{ts,tsx}",
    ],
    ignores: ["**/*.test.{ts,tsx}"],
    plugins: { "rt-ui": rtUi },
    rules: { "rt-ui/no-raw-ui": "error" },
  },
  {
    // ЕД-6: запись выбирают, а не вписывают — человек, адрес, номер письма, единица, валюта и свои списки людей и компаний
    // (ui-guards/records.mjs);
    // сегодняшнее — в `ui-guards/records-allowlist.json`, список только уменьшается.
    files: [
      "src/modules/**/*.{ts,tsx}",
      "src/features/**/*.{ts,tsx}",
      "src/entities/**/*.{ts,tsx}",
      "src/shared/ui/**/*.{ts,tsx}",
    ],
    ignores: ["**/*.test.{ts,tsx}"],
    plugins: { "rt-ui": rtUi },
    rules: { "rt-ui/records-not-text": "error" },
  },
  {
    files: ["src/shared/ui/lucide.tsx"],
    rules: { "no-restricted-imports": "off" },
  },
  {
    // сам просмотр документа — единственное место, где можно импортировать pdf.js (значки — по-прежнему из lucide.tsx)
    files: ["src/shared/ui/DocumentViewer/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          paths: [
            {
              name: "@ant-design/icons",
              message: "Значки — из shared/ui/lucide (стандарт интерфейса §5).",
            },
            {
              name: "lucide-react",
              message: "Значки — из shared/ui/lucide: там заданы размер 16 и линия 1,75.",
            },
          ],
        },
      ],
    },
  },
  {
    files: ["**/*.js"],
    extends: [js.configs.recommended],
    languageOptions: { globals: globals.node },
  },
);
