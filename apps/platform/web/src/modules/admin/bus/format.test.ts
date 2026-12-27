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
    // the strings rt_bus writes: delivery.py, core.py and its tests
    ["retries exhausted after 7 attempts; last: HTTP 503: down", "server"],
    ["retries exhausted after 7 attempts; last: HTTP 401: unauthorized", "denied"],
    ["retries exhausted after 7 attempts; last: ConnectError: refused", "unreachable"],
    ["DeadlineExceeded: no complete response within 10 s", "unreachable"],
    ["subscriber 'crm' is disabled", "deferred"],
    ["subscriber 'crm' not in subscriptions", "deferred"],
    ["no secret RT_BUS_SECRET_ERP_CRM", "deferred"],
    ["no handler for com.railtech.crm.lead.created.v1", "unhandled"],
    ["unknown type com.railtech.crm.lead.created.v2: no schema", "unhandled"],
    ["invalid data: networks/0: 'cidr' is a required property", "rejected"],
    ["ValidationError: connector_id is required", "rejected"],
    ["ValueError: cannot apply quote 666: network is down", "other"],
  ])("%s is %s", (raw, kind) => {
    expect(handlerFailure(raw)).toBe(kind);
  });
});
