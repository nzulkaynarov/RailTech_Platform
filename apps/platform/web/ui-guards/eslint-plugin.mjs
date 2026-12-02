// ESLint rule `rt-ui/no-raw-ui` (ЕВ-1а): raw AntD Drawer / Modal / Popconfirm / Table / Spin, `<table>` and
// `modal.confirm()` are forbidden in module code. Today's violations live in `allowlist.json` (path + reason); the list
// (with a count per path) may only shrink — `src/test/uiGuards.test.ts` fails when an entry is stale or the baseline count is exceeded.
import { detectRecords, isRecordsGuarded, loadRecordsAllowlist } from "./records.mjs";
import { KINDS, detectTs, isGuardedTs, loadAllowlist, webPath } from "./detect.mjs";

const allow = loadAllowlist();
/** `kind` → `path` → how many violations of that kind the file may still have (today's number, never more). */
const allowed = new Map(
  Object.entries(allow).map(([kind, entries]) => [
    kind,
    new Map(entries.map((entry) => [entry.path, entry.count])),
  ]),
);

const rule = {
  meta: {
    type: "problem",
    schema: [],
    messages: Object.fromEntries(Object.keys(KINDS).map((kind) => [kind, "{{text}}"])),
  },
  create(context) {
    const path = webPath(context.filename);
    if (!isGuardedTs(path)) return {};
    return {
      Program() {
        const seen = new Map();
        for (const hit of detectTs(context.sourceCode.text, context.filename)) {
          // a listed file keeps its existing violations; one more of the same kind (a new Drawer) is red
          const n = (seen.get(hit.kind) ?? 0) + 1;
          seen.set(hit.kind, n);
          if (n <= (allowed.get(hit.kind)?.get(path) ?? 0)) continue;
          context.report({
            loc: { line: hit.line, column: hit.column },
            messageId: hit.kind,
            data: {
              text: `${KINDS[hit.kind]} (allow-list: apps/platform/web/ui-guards/allowlist.json only for existing code)`,
            },
          });
        }
      },
    };
  },
};

// ЕД-6: a record is picked, not typed (ui-standard §8). Violations of today are in `records-allowlist.json`; the list only shrinks.
const recordsAllowed = new Set(
  loadRecordsAllowlist().map((entry) => `${entry.path}|${entry.field}`),
);
const recordsRule = {
  meta: { type: "problem", schema: [], messages: { typed: "{{text}}" } },
  create(context) {
    const path = webPath(context.filename);
    if (!isRecordsGuarded(path)) return {};
    return {
      Program() {
        for (const hit of detectRecords(context.sourceCode.text, context.filename)) {
          if (recordsAllowed.has(`${path}|${hit.field}`)) continue;
          context.report({
            loc: { line: hit.line, column: hit.column },
            messageId: "typed",
            data: {
              text: `${hit.field} is typed as text, but it is a record: ${hit.use}. If it is really free text, write "// x-free-text: ${hit.field} — why" in the file (ui-standard §8, ЕД-6).`,
            },
          });
        }
      },
    };
  },
};

export default { rules: { "no-raw-ui": rule, "records-not-text": recordsRule } };
