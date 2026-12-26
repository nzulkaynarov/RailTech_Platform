import { describe, expect, it } from "vitest";

import { handlerFailure, mergeSources } from "./format";

describe("mergeSources", () => {
  it("домен без данных на любой странице остаётся «не ответил» на следующих", () => {
    const merged = mergeSources([
      { sources: { crm: "ok", erp: "unavailable", eds: "ok" } },
      { sources: { crm: "ok", erp: "ok", eds: "forbidden" } },
    ]);
    expect(merged).toEqual({ crm: "ok", erp: "unavailable", eds: "forbidden" });
    expect(mergeSources([])).toBeUndefined();
  });
});

describe("handlerFailure", () => {
  it.each([
    ["HTTP 503: maintenance", "server"],
    ["HTTP 403: forbidden", "denied"],
    ["HTTP 422: payload.amount is not a string", "rejected"],
    ["ConnectTimeout", "unreachable"],
    ["KeyError: 'amount'", "other"],
  ])("%s is %s", (raw, kind) => {
    expect(handlerFailure(raw)).toBe(kind);
  });
});
