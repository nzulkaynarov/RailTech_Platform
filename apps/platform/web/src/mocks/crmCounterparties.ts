import { HttpResponse, http } from "msw";

import type {
  CounterpartyCounts,
  CounterpartyRow,
  CounterpartyView,
} from "../shared/api/generated/model";
import { failure } from "./adminUsers";
import { mockClientRows } from "./crmLeads";
import { pendingBankChanges } from "./edsBankChanges";
import { mockSupplierRows } from "./erpCatalog";
import { pendingPartnerApplications } from "./erpPartnerApplications";
import { mockRolelessCompanies } from "./counterpartyPick";
import { buildMe, readSession } from "./mockSession";

/**
 * Моки «Контакты · Контрагенты» (КОНТР-1): та же сборка, что в BFF — клиенты CRM, партнёры каталога и компании без роли
 * одной таблицей; вид, страница и числа видов считает «сервер». Права — как в BFF: клиенты — `crm.clients`, партнёры —
 * `erp.stock`; «Не работаем» и «Тестовые» — любой из двух; очереди — `erp.stock`/`eds.visa.legal` и `eds.payments`.
 */
type Test = string | null;

function levelOf(resource: string): boolean {
  const session = readSession();
  const me = session ? buildMe(session) : undefined;
  return Boolean(me?.resources[resource as keyof typeof me.resources]);
}

function allowedViews(): CounterpartyView[] {
  const views: CounterpartyView[] = [];
  if (levelOf("crm.clients")) views.push("all", "clients");
  if (levelOf("erp.stock")) views.push("partners");
  return [...views, "do_not_work", "test"];
}

function rowsOf(q: string | null, test: Test): CounterpartyRow[] {
  const clients = levelOf("crm.clients") ? mockClientRows(test, q) : [];
  const suppliers = levelOf("erp.stock") ? mockSupplierRows(test, q) : [];
  const clientInns = new Set(clients.flatMap((c) => c.inn ?? []));
  const clientCompanies = new Set(clients.flatMap((c) => c.company_id ?? []));
  const partnerInns = new Set(suppliers.flatMap((s) => s.tin || []));
  const partners = suppliers
    .filter((s) => !clientCompanies.has(s.id) && (!s.tin || !clientInns.has(s.tin)))
    .map((s): CounterpartyRow => ({
      id: -Number(s.id),
      name: s.name,
      inn: s.tin || null,
      in_erp: true,
      open_requests: 0,
      last_activity_at: null,
      handoff_status: null,
      do_not_work: s.do_not_work ?? false,
      relation: "partner",
      price_terms: { expired_count: s.expired_count, expiring_count: s.expiring_count },
    }));
  const known = new Set([...clientCompanies, ...suppliers.map((s) => s.id)]);
  const roleless = mockRolelessCompanies(test, q)
    .filter((o) => !known.has(o.id))
    .map((o): CounterpartyRow => ({
      id: -Number(o.id),
      name: o.name,
      inn: o.inn,
      in_erp: true,
      open_requests: 0,
      last_activity_at: null,
      handoff_status: null,
      do_not_work: false,
      roles: [],
      relation: "none",
      price_terms: null,
    }));
  const tagged = clients.map((row): CounterpartyRow => {
    const roles = row.roles;
    const client = roles?.some((r) => r.role === "client") ?? false;
    const partner = roles?.some((r) => r.role === "partner") ?? false;
    const relation: CounterpartyRow["relation"] = roles
      ? client && partner
        ? "both"
        : client
          ? "client"
          : partner
            ? "partner"
            : "none"
      : row.inn && partnerInns.has(row.inn)
        ? "both"
        : "client";
    return { ...row, relation, price_terms: null };
  });
  return [...tagged, ...partners, ...roleless];
}

function inView(row: CounterpartyRow, view: CounterpartyView): boolean {
  if (view === "clients") return row.relation === "client" || row.relation === "both";
  if (view === "partners") return row.relation === "partner" || row.relation === "both";
  if (view === "do_not_work") return row.do_not_work === true;
  return true;
}

export const crmCounterpartiesHandlers = [
  http.get("*/api/v1/crm/counterparties/counts", () => {
    if (!readSession()) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    const views = allowedViews();
    if (!levelOf("crm.clients") && !levelOf("erp.stock")) {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
    }
    const count = (view: CounterpartyView, test: Test) =>
      views.includes(view) ? rowsOf(null, test).filter((r) => inView(r, view)).length : null;
    const applications = levelOf("erp.stock") || levelOf("eds.visa.legal");
    const bank = levelOf("eds.payments");
    const counts: CounterpartyCounts = {
      all: count("all", null),
      clients: count("clients", null),
      partners: count("partners", null),
      do_not_work: count("do_not_work", null),
      test: count("test", "only"),
      waiting:
        applications || bank
          ? (applications ? pendingPartnerApplications() : 0) + (bank ? pendingBankChanges() : 0)
          : null,
    };
    return HttpResponse.json(counts);
  }),

  http.get("*/api/v1/crm/counterparties", ({ request }) => {
    if (!readSession()) return failure(401, "SESSION_EXPIRED", "Сессия истекла");
    const query = new URL(request.url).searchParams;
    const view = (query.get("view") ?? "all") as CounterpartyView;
    if (!allowedViews().includes(view) || (!levelOf("crm.clients") && !levelOf("erp.stock"))) {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff");
    }
    const pageSize = Number(query.get("page_size") ?? "25");
    const page = Number(query.get("page") ?? "1");
    const chosen = rowsOf(query.get("q"), view === "test" ? "only" : null).filter((r) =>
      inView(r, view),
    );
    return HttpResponse.json({
      items: chosen.slice((page - 1) * pageSize, page * pageSize),
      total: chosen.length,
      page,
      page_size: pageSize,
      view,
    });
  }),
];
