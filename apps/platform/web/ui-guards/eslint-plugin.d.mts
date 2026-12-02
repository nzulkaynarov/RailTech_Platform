import type { Rule } from "eslint";

declare const plugin: { rules: Record<"no-raw-ui" | "records-not-text", Rule.RuleModule> };
export default plugin;
