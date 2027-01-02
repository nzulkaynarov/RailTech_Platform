import type { Page } from "@playwright/test";

// Data of real length for the geometry walk: the mock fixtures are short, so a screen that fits them can still cut a
// real company name, a full name or a seven-digit sum. The answers of the API are lengthened in the page itself.

/**
 * Lengthens names and sums in every JSON answer of `fetch`. Identifiers, codes and statuses stay. Call before the
 * application opens.
 */
export async function withLongData(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const PERSON = "Константинопольский Александр Владиславович";
    const COMPANY = "ООО «Восточно-Сибирское производственное объединение машин»";
    const lengthen = (key: string, value: unknown, owner: Record<string, unknown>): unknown => {
      // a capability the person holds only partly: its note stands beside the name
      if (key === "partial" && typeof value === "boolean" && "levels" in owner) return true;
      if (typeof value !== "string" || value === "") return value;
      // who signed a line: a name in a narrow column
      if (key === "by" && /^\p{Lu}\p{Ll}+/u.test(value)) return PERSON;
      if (key === "full_name") return PERSON;
      if (key === "client_name" || key === "company_name" || key === "supplier_name") {
        return COMPANY;
      }
      // a person or a company inside a reference: the name has more than one word
      if (key === "name" && value.includes(" ") && ("id" in owner || "crm_user_id" in owner)) {
        if (/[«"]|ООО|АО |МЧЖ/.test(value)) return COMPANY;
        if (/^\p{Lu}\p{Ll}+ \p{Lu}\p{Ll}+/u.test(value)) return PERSON;
        return value;
      }
      if (/^(amount|price|total|sum)(_|$)|_(amount|price|total)$/.test(key)) {
        return /^\d+(\.\d+)?$/.test(value) && Number(value) > 0 ? "9876543.21" : value;
      }
      return value;
    };
    const walk = (node: unknown): unknown => {
      if (Array.isArray(node)) return node.map(walk);
      if (node === null || typeof node !== "object") return node;
      const source = node as Record<string, unknown>;
      return Object.fromEntries(
        Object.entries(source).map(([key, value]) => [key, lengthen(key, walk(value), source)]),
      );
    };
    const real = window.fetch.bind(window);
    window.fetch = async (...args) => {
      const response = await real(...args);
      const type = response.headers.get("content-type") ?? "";
      if (!response.ok || !type.includes("application/json")) return response;
      const body: unknown = await response
        .clone()
        .json()
        .catch(() => undefined);
      if (body === undefined) return response;
      return new Response(JSON.stringify(walk(body)), {
        status: response.status,
        headers: response.headers,
      });
    };
  });
}
