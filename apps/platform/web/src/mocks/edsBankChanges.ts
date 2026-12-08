import { HttpResponse, http } from "msw";

import type { BankChangeItem } from "../shared/api/generated/model";
import { readSession } from "./mockSession";
import { stepUpRefusal } from "./secondFactor";

const SEED: BankChangeItem[] = [
  {
    id: "501",
    company_id: "42",
    company_name: "ООО «Северный Путь»",
    company_inn: "305123456",
    company_phone: "+998 71 200 00 01",
    company_archived: false,
    status: "pending",
    stale: false,
    old_bank_details: "р/с 20208000123456789001 в АКИБ «Пример»",
    new_bank_details: "р/с 20208000555566667777 в банке «Образец»",
    requested_by_name: "Дильшод Каримов",
    requested_by_email: "admin@north.example",
    requested_ip: "203.0.113.7",
    on_behalf: null,
    created_at: "2026-11-08T10:15:00+05:00",
    decided_at: null,
    decided_by_name: null,
    reject_reason: null,
  },
];

let items = SEED.map((item) => ({ ...item }));

export function resetBankChangesMock(): void {
  items = SEED.map((item) => ({ ...item }));
}

/** Сколько смен реквизитов ждёт решения — число вида «Ждут решения» (КОНТР-1). */
export function pendingBankChanges(): number {
  return items.filter((item) => item.status === "pending").length;
}

function list(url: URL) {
  const status = url.searchParams.get("status");
  return {
    items: status ? items.filter((item) => item.status === status) : items,
    pending_count: items.filter((item) => item.status === "pending").length,
  };
}

/** Счёт партнёра со слов (ПАРТНЁР-ЗАМЕЧАНИЯ): встаёт в ту же очередь на проверку бухгалтера. */
export function recordPartnerAccount(
  companyId: string,
  body: {
    source: string;
    person: string;
    occurred_on: string;
    comment?: string;
    account: string;
    party?: "partner" | "client";
  },
): BankChangeItem | "pending" {
  if (items.some((row) => row.company_id === companyId && row.status === "pending")) {
    return "pending";
  }
  const created: BankChangeItem = {
    id: String(500 + items.length + 1),
    company_id: companyId,
    company_name: body.party === "client" ? "Клиент без Кабинета" : "Партнёр без Кабинета",
    company_inn: "305000111",
    company_phone: "",
    company_archived: false,
    status: "pending",
    stale: false,
    old_bank_details: "",
    new_bank_details: `р/с ${body.account}`,
    requested_by_name: "Снабженец",
    requested_by_email: "supply@example.test",
    requested_ip: null,
    on_behalf: {
      source: body.source as "email",
      person: body.person,
      occurred_on: body.occurred_on,
      recorded_by: "Снабженец",
      comment: body.comment ?? "",
      party: body.party ?? "partner",
    },
    created_at: new Date().toISOString(),
    decided_at: null,
    decided_by_name: null,
    reject_reason: null,
  };
  items = [created, ...items];
  return created;
}

export const edsBankChangesHandlers = [
  http.get("*/eds/payments/bank-changes", ({ request }) => {
    if (!readSession()) return new HttpResponse(null, { status: 401 });
    return HttpResponse.json(list(new URL(request.url)));
  }),
  http.post("*/eds/payments/bank-changes/:id/approve", ({ params, request }) => {
    const refusal = stepUpRefusal(request);
    if (refusal) return refusal;
    const item = items.find((row) => row.id === params["id"]);
    if (!item) return new HttpResponse(null, { status: 404 });
    if (item.status === "rejected") {
      return HttpResponse.json(
        {
          code: "CONFLICT",
          message: "Запрос уже решён.",
          details: { reason: "bank_change_not_pending" },
        },
        { status: 409 },
      );
    }
    item.status = "approved";
    item.decided_at = "2026-11-08T11:00:00+05:00";
    item.decided_by_name = "Бухгалтер";
    return HttpResponse.json(item);
  }),
  http.post("*/eds/payments/bank-changes/:id/reject", async ({ params, request }) => {
    const item = items.find((row) => row.id === params["id"]);
    if (!item) return new HttpResponse(null, { status: 404 });
    const body = (await request.json().catch(() => ({}))) as { reason: string };
    item.status = "rejected";
    item.reject_reason = body.reason;
    item.decided_at = "2026-11-08T11:00:00+05:00";
    return HttpResponse.json(item);
  }),
];
