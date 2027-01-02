import type {
  MenuCounter,
  ObjectRef,
  PaymentCard,
  ProjectRow,
  QueueCard,
  QueueItem,
} from "../shared/api/generated/model";
import { QUEUE, allows } from "../app/rbac.generated";
import { type MockCalcRow, myCalcRows, myRequestsCount } from "./erpCalc";
import { invoiceTabCounts } from "./edsPayments";
import { companyToday, readInvoices } from "./fixtures/payments";
import { actDelivered, readProjects, toRow } from "./fixtures/projects";
import type { MockRole } from "./fixtures/roles";
import { readSession, sessionRoles } from "./mockSession";

/**
 * «Мои задачи»: работа ERP (D2-8) — те же правила, что у BFF (`bff/app/feeds/erp_work.py`), поверх тех же демо-складов, что
 * экраны «Расчёт», «Счета и оплаты» и «Проекты»: действие на экране меняет очередь, счётчики меню и карточки (U1: моки не
 * задают числа вручную). Вид строки — по секции `queue` каталога; одна строка на действие, у совмещённой роли дублей нет.
 */
type Kind = QueueItem["kind"];

const seg = (value: string) => encodeURIComponent(value);
const NBSP = " ";

function money(amount: string, currency: string): string {
  const value = Number(amount);
  const whole = Number.isInteger(value);
  const shown = (whole ? String(value) : value.toFixed(2))
    .replace(".", ",")
    .replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
  return `${shown}${NBSP}${currency === "UZS" ? "сум" : currency}`;
}

const join = (...parts: (string | null | undefined)[]) => parts.filter(Boolean).join(" · ");

/**
 * «Решающая» роль, как `is_decider_role` в `feeds/work_roles.py` BFF (ЕВ-5а): держит оба раздела одобрения полным уровнем —
 * одобрение КП (`eds.drafts`) и согласование служебок (`eds.memo.approve`). Название и код роли не смотрим.
 */
export function isDeciderRole(role: { access: Partial<Record<string, string>> }): boolean {
  return role.access["eds.drafts"] === "full" && role.access["eds.memo.approve"] === "full";
}

/**
 * Роли исполнения — роли «вида» без «решающих» (решение архитектора 2026-11-02, как `feeds/work_roles.py` BFF): в очереди
 * директора и ролей с теми же разделами одобрения только решения, исполнение ERP — у остальных ролей по каталогу.
 */
function executors(view: readonly MockRole[]): MockRole[] {
  return view.filter((role) => !isDeciderRole(role));
}

function roleFor(view: readonly MockRole[], kind: Kind): MockRole | undefined {
  const need = QUEUE[kind];
  return executors(view).find((role) => allows(role.access, need.resource, need.level));
}

function full(view: readonly MockRole[], resource: string): boolean {
  return executors(view).some((role) => role.access[resource] === "full");
}

function userName(): string | null {
  const session = readSession();
  return session ? (sessionRoles(session)?.user.name ?? null) : null;
}

/** Бейдж срока по календарю компании, как `due_label` BFF: прошёл — просрочено, сегодня, завтра, иначе — дата. */
function dueLabel(due: string): QueueItem["due_label"] {
  const today = companyToday();
  if (due < today) return "overdue";
  if (due === today) return "today";
  const next = new Date(`${today}T12:00:00Z`);
  next.setUTCDate(next.getUTCDate() + 1);
  return due === next.toISOString().slice(0, 10) ? "tomorrow" : "later";
}

// --- расчёт ------------------------------------------------------------------------------------

/** Зоны виз, право которых держит сотрудник по любой своей роли (в том числе «решающей»), как `my_zones` ERP. */
function heldZones(view: readonly MockRole[]): ("goods" | "services")[] {
  return [
    ...(view.some((role) => role.access["erp.calc.goods"] === "full") ? (["goods"] as const) : []),
    ...(view.some((role) => role.access["erp.calc.services"] === "full")
      ? (["services"] as const)
      : []),
  ];
}

/** Кнопку «Взять расчёт» в строке «решающий» не получает (матрица ролей исполнения, как BFF). */
function takeZones(row: MockCalcRow, decider: boolean): ("goods" | "services")[] {
  return decider ? [] : row.myZones.flatMap((z) => (z.can_take ? [z.zone] : []));
}

function calcReason(row: MockCalcRow, decider: boolean): string {
  if (row.myZones.some((z) => z.kind === "assigned")) return "расчёт поручен вам";
  if (row.myZones.some((z) => z.can_take) && !takeZones(row, decider).length) {
    return "зона свободна — взять расчёт можно в самом расчёте";
  }
  return "зона свободна — право у вас";
}

function calcAction(row: MockCalcRow, view: readonly MockRole[]): string | null {
  // D26G-3: клиент отклонил КП — решение менеджеру (роли с клиентами на полном доступе), как BFF
  if (row.state === "rejected" && row.rejectedBy === "client") {
    return full(view, "crm.clients") ? "Клиент отклонил КП по заявке" : null;
  }
  if (row.state === "not_started") return "Начать расчёт по заявке";
  if (row.state === "returned") return "Доработать расчёт по заявке";
  if (row.state !== "in_progress") return null;
  const mine = [
    ...(row.myZones.some((z) => z.zone === "goods") ? (["stock", "supply"] as const) : []),
    ...(row.myZones.some((z) => z.zone === "services") ? (["engineer"] as const) : []),
  ];
  if (mine.some((group) => row.visas[group] === "waiting")) {
    return "Завизировать строки расчёта по заявке";
  }
  const states = [row.visas.stock, row.visas.supply, row.visas.engineer];
  if (states.includes("done") && states.every((s) => s === "none" || s === "done")) {
    return "Отправить директору расчёт по заявке";
  }
  return "Рассчитать заявку";
}

function calcItems(view: readonly MockRole[]): QueueItem[] {
  // `calc_task` решающей роли тоже приходит, когда ERP назвал ей зону (RESP-CALC-HOME): роль берём среди всех
  const need = QUEUE["calc_task"];
  const role = view.find((r) => allows(r.access, need.resource, need.level));
  const name = userName();
  if (!role || !name) return [];
  const decider = !roleFor(view, "calc_task");
  return myCalcRows(name, heldZones(view)).flatMap((row): QueueItem[] => {
    if (decider && row.myZones.length === 0) return [];
    const action = calcAction(row, view);
    if (!action) return [];
    return [
      {
        id: `calc:${row.number}`,
        role_id: role.id,
        kind: "calc_task",
        reason: calcReason(row, decider),
        take_zones: takeZones(row, decider),
        title: `${action} ${row.number}`,
        subtitle: join(
          row.state === "rejected"
            ? row.rejectReason
              ? `Причина: ${row.rejectReason}`
              : "Причина не указана"
            : null,
          row.client,
          row.title,
          row.letter_number ? `по письму ${row.letter_number}` : null,
        ),
        due_label: dueLabel(row.due),
        due_at: new Date(`${row.due}T18:59:59Z`).toISOString(),
        object: {
          kind: "request",
          number: row.number,
          title: row.title,
          path: `/erp/calc/${seg(row.number)}`,
          step: "CALCULATION",
        },
      },
    ];
  });
}

// --- счета ------------------------------------------------------------------------------------

const invoiceRef = (card: PaymentCard): ObjectRef => ({
  kind: "invoice",
  number: card.number,
  title: card.client_name,
  path: `/eds/payments/${String(card.id)}?panel=open&tab=payment`,
});

function invoiceItems(view: readonly MockRole[]): QueueItem[] {
  const confirm = roleFor(view, "confirm_payment");
  const issue = roleFor(view, "issue_invoice");
  const items: QueueItem[] = [];
  for (const card of readInvoices()) {
    if (confirm && card.status === "proof_received" && card.has_pending_proof) {
      items.push({
        id: `invoice:${String(card.id)}:confirm`,
        role_id: confirm.id,
        kind: "confirm_payment",
        title: `Подтвердить оплату по счёту ${card.number}`,
        subtitle: join(
          card.client_name,
          money(card.balance.amount, card.balance.currency),
          card.project_number,
          "подтверждение получено",
        ),
        due_label: "later",
        object: invoiceRef(card),
      });
    }
    if (issue && card.status === "draft") {
      items.push({
        id: `invoice:${String(card.id)}:issue`,
        role_id: issue.id,
        kind: "issue_invoice",
        title: `Выставить счёт ${card.number}`,
        subtitle: join(
          card.client_name,
          money(card.amount.amount, card.amount.currency),
          card.project_number,
        ),
        due_label: "later",
        object: invoiceRef(card),
      });
    }
  }
  return items;
}

// --- договор и акт ----------------------------------------------------------------------------

function contractStep(row: ProjectRow): [Kind, string, string] | null {
  const c = row.documents.contract;
  if (!c) {
    return row.problems.includes("no_contract")
      ? ["issue_contract", "Сформировать проект договора по", "КП принято клиентом"]
      : null;
  }
  if (c.our_turn === "answer_remarks") {
    return [
      "issue_contract",
      `Ответить на замечания клиента по договору ${c.number} по`,
      "замечания клиента ждут нашего ответа",
    ];
  }
  if (c.our_turn === "new_edition") {
    return [
      "issue_contract",
      `Подготовить новую редакцию договора ${c.number} по`,
      "правка клиента принята, в тексте договора её нет",
    ];
  }
  if (c.status === "project" && !c.sent_to_client && c.send_blocker_code) {
    // Х-1: слово по факту блокировки ERP, не по статусу
    return c.send_blocker_code === "visas_pending"
      ? ["issue_contract", `Ждёт виз договор ${c.number} по`, "визы собираются"]
      : ["issue_contract", `Отправить на визы договор ${c.number} по`, "визы не собраны"];
  }
  if (c.status === "project" && !c.sent_to_client) {
    return [
      "issue_contract",
      `Отправить клиенту проект договора ${c.number} по`,
      "проект не отправлен",
    ];
  }
  if (c.status === "client_agreed" || c.status === "issued_at_operator") {
    // КОНТРАКТ-РОЛИ: пока нашей подписи нет, «отметить подписанным» рано (как `_contract_step` BFF)
    if (!c.signed_by_us) {
      return c.signing_state
        ? null
        : [
            "issue_contract",
            `Отправить на визы договор ${c.number} по`,
            "клиент согласовал, нашей подписи нет",
          ];
    }
    return [
      "attach_scan",
      `Внести скан, подписанный клиентом: договор ${c.number} по`,
      "договор ожидает подписания",
    ];
  }
  if (c.status === "rejected") {
    return ["issue_contract", `Доработать договор ${c.number} по`, "клиент отклонил"];
  }
  return null;
}

function actStep(row: ProjectRow, delivered: boolean): [string, string] | null {
  const { act, invoice } = row.documents;
  if (act?.status === "returned")
    return [`Выпустить заново акт ${act.number} по`, "заказчик вернул акт"];
  // Акт — после доставки (СЦ-9): до неё строки нет.
  if (!act && delivered && row.client_status === "fulfilling" && invoice?.status === "paid") {
    return ["Выпустить акт по", "товар доставлен, счета оплачены"];
  }
  return null;
}

function projectItems(view: readonly MockRole[]): QueueItem[] {
  const items: QueueItem[] = [];
  for (const project of readProjects()) {
    const row = toRow(project);
    const path = () => `/eds/projects/${seg(row.number)}`;
    if (row.step === "CONTRACT") {
      const step = contractStep(row);
      const role = step ? roleFor(view, step[0]) : undefined;
      if (step && role) {
        const c = row.documents.contract;
        items.push({
          id: `project:${row.number}:contract`,
          role_id: role.id,
          kind: step[0],
          title: `${step[1]} ${row.number}`,
          subtitle: join(row.client_name, row.title, step[2]),
          due_label: "later",
          object: {
            kind: c ? "contract" : "project",
            number: c ? c.number : row.number,
            title: row.client_name,
            path: path(),
          },
        });
      }
    }
    const act = row.step === "PAYMENT" ? actStep(row, actDelivered(project)) : null;
    const actRole = roleFor(view, "issue_act");
    if (act && actRole) {
      const a = row.documents.act;
      items.push({
        id: `project:${row.number}:act`,
        role_id: actRole.id,
        kind: "issue_act",
        title: `${act[0]} ${row.number}`,
        subtitle: join(row.client_name, row.title, act[1]),
        due_label: "later",
        object: {
          kind: a ? "act" : "project",
          number: a ? a.number : row.number,
          title: row.client_name,
          path: path(),
        },
      });
    }
  }
  return items;
}

/** Строки «Моих задач» из работы ERP для ролей «вида». */
export function erpWorkQueueItems(view: readonly MockRole[]): QueueItem[] {
  return [...calcItems(view), ...invoiceItems(view), ...projectItems(view)];
}

/** Бейджи «Мои расчёты» и «Счета и оплаты» — из тех же строк (как `build_counters` BFF). */
export function erpWorkCounters(view: readonly MockRole[]): MenuCounter[] {
  const out: MenuCounter[] = [];
  if (roleFor(view, "calc_task")) {
    const calc = myRequestsCount();
    out.push({
      module: "erp",
      section: "calc",
      count: calc,
      attention: calc > 0,
      view: "/erp/requests?mine=1",
    });
  }
  if (roleFor(view, "confirm_payment") || roleFor(view, "issue_invoice")) {
    const tabs = invoiceTabCounts();
    const proofs = roleFor(view, "confirm_payment") ? tabs.proofs : 0;
    const toIssue = roleFor(view, "issue_invoice") ? tabs.to_issue : 0;
    const [tab, count] = proofs > 0 || toIssue === 0 ? ["proofs", proofs] : ["to_issue", toIssue];
    out.push({
      module: "eds",
      section: "payments",
      count,
      attention: count > 0,
      view: `/eds/payments?show=${tab}`,
    });
  }
  return out;
}

/** Карточки «Платёжки на подтверждение» и «Счета к выставлению» (как `build_cards` BFF). */
export function erpWorkCards(view: readonly MockRole[]): QueueCard[] {
  const items = erpWorkQueueItems(view);
  const cards: QueueCard[] = [];
  if (roleFor(view, "confirm_payment")) {
    cards.push({
      key: "payments_to_confirm",
      label: "Оплаты на подтверждение",
      count: items.filter((i) => i.kind === "confirm_payment").length,
      hint: "Документы · Счета и оплаты",
      path: "/eds/payments?show=proofs",
    });
  }
  if (roleFor(view, "issue_invoice")) {
    cards.push({
      key: "invoices_to_issue",
      label: "Счета к выставлению",
      count: items.filter((i) => i.kind === "issue_invoice").length,
      hint: "Документы · Счета и оплаты",
      path: "/eds/payments?show=to_issue",
    });
  }
  return cards;
}
