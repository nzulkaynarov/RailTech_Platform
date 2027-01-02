import type {
  ClientReceives,
  DocumentClientLink,
  ProjectAct,
  ProjectActActionsItem,
  ProjectAwaiting,
  ProjectDeputyVisa,
  ProjectCancelledDocument,
  ProjectCard,
  ProjectContract,
  ProjectContractActionsItem,
  ProjectContractTemplate,
  ProjectContractRemark,
  ClientOnBehalfSource,
  ProjectContractTerm,
  ProjectContractSendBlocker,
  ProjectDeliveryAction,
  ProjectDeliveryLine,
  ProjectDeliveryLineRecord,
  ProjectFulfillment,
  ProjectInvoice,
  ProjectJournalEntry,
  ProjectMoney,
  ProjectPerson,
  ProjectRow,
  ProjectWhoCan,
} from "../../shared/api/generated/model";
import { letterMail } from "../mailDelivery";
import { buildMe, readSession } from "../mockSession";
import { clientRefOf } from "../pictures";

/**
 * Вымышленные проекты для MSW (D2-5, BFF 0.26.0): те же формы, что вернёт BFF по `platform-bff.yaml`; поведение переходов
 * повторяет ERP (`crm/services/contract_flow.py`, `act_flow.py`, `projects.py`). Названия компаний и имена выдуманы
 * (репозиторий публичный). Состояние живёт в памяти страницы: действие меняет документ, и следующий запрос его видит;
 * `resetProjects()` возвращает исходное (тесты).
 */
const money = (amount: string): ProjectMoney => ({ amount, currency: "UZS" });
const person = (id: number, name: string): ProjectPerson => ({ id, name });
export const MANAGER = person(2, "Демо Менеджеров");
export const OTHER_MANAGER = person(7, "Демо Помощников");
export const ACCOUNTANT = person(51, "Демо Бухгалтеров");
export const DIRECTOR = person(1, "Демо Директоров");
export const STOREKEEPER = person(60, "Демо Складов");
/** Сотрудник сессии мока -> id сотрудника ERP (фильтр «мои») */
export const MOCK_STAFF_ID: Record<string, number> = {
  "u-demo-manager": 2,
  "u-demo-director": 1,
  "u-demo-accountant": 51,
};

type ContractWord = ProjectContract["status"];
type ActWord = ProjectAct["status"];

interface MutableContract {
  id: number;
  number: string;
  status: ContractWord;
  sent_to_client: boolean;
  /** БЕЗ-КАНАЛА-1: у клиента нет адреса — договор «отправлен», но ничего не ушло; нет поля — адрес есть. */
  unreachable?: boolean;
  total: ProjectMoney;
  created_at: string;
  client_agreed_at: string | null;
  signed_at: string | null;
  has_scan: boolean;
  /** SIGN-ORDER-2: клиент высказался и ход за нами (как `our_turn` ERP); нет поля — нет. */
  our_turn?: "answer_remarks" | "new_edition" | null;
  /** SIGN-ORDER-2: принятая редакция клиента, которой нет в тексте договора. */
  agreed_remark?: ProjectContract["agreed_remark"];
  /** OBL-1: что внесено на бумаге (подписант, кто внёс); нет поля — оригинал не вносили */
  paper?: NonNullable<ProjectContract["paper_original"]>;
  /** ДОК-10: договор собран из утверждённого шаблона; шаги пути и «что мешает» считает `templateOf` из фактов */
  template?: MutableContractTemplate;
  /** Х-1: визы маршрута подписи до отправки клиенту; нет поля — собраны (все прежние проекты уже у клиента). */
  visas?: "none" | "pending" | "returned" | "no_holder" | "collected" | "collecting" | "signed";
  /** CONTRACT-TURN-2: подписали от компании до отправки (подпись без запроса и кода проверки). */
  signed_before_send?: boolean;
  /** ДС-1: отказ от продления записан (срок считает `termOf` из факта подписи; нет поля — не отказывались). */
  term_declined_by?: "company" | "client";
  /** ДС-1: продлён соглашением — новый срок до этой даты. */
  term_until?: string;
  /** «Ждём»: у шага много исполнителей (длинный список) — вместо демо-сотрудников с правом шага. */
  awaiting_who?: ProjectPerson[];
  /** Только мок: «что ждёт сделка», как его назвал бы маршрут EDS этому сотруднику (SIGN-NEXT-1) */
  mock_awaiting?: ProjectAwaiting;
  /** Только мок: визы, поставленные заместителем (SIGN-DEPUTY-1) */
  mock_deputy_visas?: ProjectDeputyVisa[];
  /** ДП-1: замечания контрагента на согласовании (разбор, ответы); права этого сотрудника — `remarkActions`. */
  remark?: Omit<ProjectContractRemark, "actions" | "awaiting" | "dispute">;
  /** ДП-1: кто ещё должен ответить (имена из мира мока) */
  remark_awaiting?: ProjectPerson[];
  /** КЛИЕНТ-ЗАМЕЧАНИЯ: замечания записал сотрудник со слов клиента (нет поля — из Кабинета). */
  remark_on_behalf?: ClientOnBehalfSource;
  /** КЛИЕНТ-ЗАМЕЧАНИЯ: отказ клиента от продления записал сотрудник со слов клиента. */
  term_on_behalf?: ClientOnBehalfSource;
}

export interface MutableContractTemplate {
  id: number;
  name: string;
  edition: number;
  deviation: "none" | "requested" | "approved" | "rejected";
  deviation_text: string;
  signed_ours_at: string | null;
}

interface MutableAct {
  id: number;
  number: string;
  status: ActWord;
  total: ProjectMoney;
  issued_at: string | null;
  signed_at: string | null;
  rejection_reason: string;
  has_scan: boolean;
  /** OUTBOX: когда акт ушёл клиенту; `null` — выпущен, но не отправлен; поля нет — отправлен при выпуске (данные мока) */
  sent_to_client_on?: string | null;
}

export interface ProjectState {
  id: number;
  year: number;
  title: string;
  client: string;
  created_at: string;
  manager: ProjectPerson;
  total: ProjectMoney;
  quote: { id: number; number: string; version: number; outgoing: string; valid_until: string };
  contract: MutableContract | null;
  invoices: ProjectInvoice[];
  act: MutableAct | null;
  /** Отменённые счета и акты: остаются в проекте строкой «Отменён» с причиной (DOC-CANCEL) */
  cancelled?: MockCancelled[];
  journal: ProjectJournalEntry[];
  fulfillment?: MockFulfillment | null;
  lines?: MockLine[];
  /** SUPPLY-STUCK: позиции без склада, резерва и заказа партнёру */
  missing?: { item_id: number; title: string; quantity: number; unit: string }[];
  /** WAY-3: шаг поставки, который мок из состояния проекта не выводит. */
  delivery_step?: { wait: NonNullable<ProjectCard["delivery_wait"]>; order: string | null };
  /** SHIP-NEXT-1: трек-номера складских отгрузок. */
  trackings?: string[];
}

export interface MockCancelled {
  kind: "invoice" | "act";
  id: number;
  number: string;
  total: ProjectMoney | null;
  at: string;
  reason: string;
}

/** Строка поставки в памяти мока: действия сотрудника считает `toCard` (как ERP по статусу и праву склада). */
export type MockLine = Omit<
  ProjectDeliveryLine,
  "actions" | "client_record" | "shipped_quantity"
> & {
  shipped_quantity?: number | null;
  record?: ProjectDeliveryLineRecord | null;
};

/** Исполнение в памяти мока: отметки и ссылку на файл считает `toCard` (как ERP и BFF). */
export type MockFulfillment = Omit<
  ProjectFulfillment,
  "actions" | "proof_url" | "goods_not_shipped"
> & {
  goods_not_shipped?: boolean;
};

/** Отметки доставки (L0-1): как `sales/services/delivery_progress.TRANSITIONS` ERP. */
export const DELIVERY_FROM: Record<ProjectDeliveryAction, readonly string[]> = {
  in_transit: ["PENDING", "SHIPPED"],
  delivered: ["PENDING", "SHIPPED", "IN_TRANSIT"],
};

/** SHIP-NEXT-1: как `delivery_wait.next_mark` ERP — отметка, которую ждёт отгруженный проект. */
function deliveryMarkOf(p: ProjectState): ProjectDeliveryAction | null {
  const status = p.fulfillment?.status;
  if (stepOf(p) === "DONE") return null;
  return status === "SHIPPED" ? "in_transit" : status === "IN_TRANSIT" ? "delivered" : null;
}

/** WAY-3: как `sales/services/delivery_wait` ERP — что сделать прежде, чем доставка отмечена. */
function deliveryWaitOf(p: ProjectState, issuable: boolean): ProjectCard["delivery_wait"] {
  const f = p.fulfillment;
  if (stepOf(p) === "DONE") return null;
  if (!f && !issuable) return "invoice";
  if (f && ["DELIVERED", "ACCEPTED", "DISPUTED"].includes(f.status ?? "")) return null;
  if (deliveryMarkOf(p)) return "mark";
  if (!f?.goods_not_shipped) return "mark";
  if (p.delivery_step) return p.delivery_step.wait;
  return (p.missing ?? []).length > 0 ? "order" : "shipment";
}

/** SHIP-NEXT-2: как `_delivery_closing` ERP — что остаётся после доставки; у выполненного проекта приёмки не ждут. */
function deliveryClosingOf(p: ProjectState): ProjectCard["delivery_closing"] {
  const status = p.fulfillment?.status ?? "";
  if (!["DELIVERED", "DISPUTED"].includes(status)) return null;
  if (status === "DISPUTED" || (p.lines ?? []).some((line) => line.status === "disputed")) {
    return "claim";
  }
  return stepOf(p) === "DONE" ? null : "acceptance";
}

function deliveryCanAct(
  p: ProjectState,
  issuable: boolean,
  writer: boolean,
  marker: boolean,
): boolean {
  const wait = deliveryWaitOf(p, issuable);
  if (wait === "invoice") return writer;
  return wait !== null && marker;
}

function fulfillmentOf(p: ProjectState, marker: boolean): ProjectFulfillment | null {
  const f = p.fulfillment;
  if (!f) return null;
  const actions = (Object.keys(DELIVERY_FROM) as ProjectDeliveryAction[]).filter(
    (action) => marker && !f.goods_not_shipped && DELIVERY_FROM[action].includes(f.status ?? ""),
  );
  return {
    ...f,
    goods_not_shipped: f.goods_not_shipped ?? false,
    actions,
    proof_url: f.proof_name ? `/api/v1/eds/projects/${numberOf(p)}/delivery/proof` : null,
  };
}

const entry = (
  code: string,
  document: ProjectJournalEntry["document"],
  number: string,
  text: string,
  at: string,
  actor: string | null,
  reason = "",
): ProjectJournalEntry => ({ at, code, text, actor_name: actor, document, number, reason });

function invoice(
  id: number,
  number: string,
  status: ProjectInvoice["status"],
  amount: string,
): ProjectInvoice {
  const paid = status === "paid" ? amount : "0.00";
  return {
    id,
    number,
    status,
    total: money(amount),
    paid: money(paid),
    balance_due: money(status === "paid" ? "0.00" : amount),
    issued_at: "2026-10-24",
    due_date: status === "overdue" ? "2026-10-20" : "2026-11-07",
    has_pdf: true,
    sent_to_client: status === "paid",
    sent_to_client_on: status === "paid" ? "2026-10-24" : null,
  };
}

function seed(): ProjectState[] {
  return [
    {
      id: 104,
      year: 2026,
      title: "Приводы задвижек",
      client: "ООО «Демо-Трейд»",
      created_at: "2026-10-20T09:20:00+05:00",
      manager: MANAGER,
      total: money("125000000.00"),
      quote: {
        id: 1203,
        number: "КП-2026/115",
        version: 2,
        outgoing: "ИСХ-082/26",
        valid_until: "2026-11-27",
      },
      // КП принято, проект договора ещё не сформирован: бухгалтер создаёт его кнопкой
      contract: null,
      invoices: [],
      act: null,
      journal: [],
    },
    {
      // Х-1: проект договора готов и визы собраны — его можно отправить клиенту
      id: 111,
      year: 2026,
      title: "Насосные агрегаты",
      client: "ООО «Демо-Трейд»",
      created_at: "2026-10-23T09:00:00+05:00",
      manager: MANAGER,
      total: money("38000000.00"),
      quote: {
        id: 1220,
        number: "КП-2026/121",
        version: 1,
        outgoing: "ИСХ-086/26",
        valid_until: "2026-11-30",
      },
      contract: {
        id: 321,
        number: "ДОГ-2026/111",
        status: "project",
        sent_to_client: false,
        total: money("38000000.00"),
        created_at: "2026-11-20T10:00:00+05:00",
        client_agreed_at: null,
        signed_at: null,
        has_scan: false,
        visas: "collected",
      },
      invoices: [],
      act: null,
      journal: [],
    },
    {
      id: 105,
      year: 2026,
      title: "Профильные скрепления",
      client: "АО «Демо-Транс»",
      created_at: "2026-10-21T10:00:00+05:00",
      manager: OTHER_MANAGER,
      total: money("56000000.00"),
      quote: {
        id: 1210,
        number: "КП-2026/116",
        version: 1,
        outgoing: "ИСХ-083/26",
        valid_until: "2026-11-28",
      },
      contract: {
        id: 312,
        number: "ДОГ-2026/105",
        status: "project",
        sent_to_client: true,
        total: money("56000000.00"),
        created_at: "2026-10-22T10:00:00+05:00",
        client_agreed_at: null,
        signed_at: null,
        has_scan: false,
      },
      invoices: [],
      act: null,
      journal: [
        entry(
          "contract.sent_to_client",
          "contract",
          "ДОГ-2026/105",
          "Проект договора отправлен клиенту на согласование",
          "2026-10-22T10:05:00+05:00",
          "Демо Бухгалтеров",
        ),
      ],
    },
    {
      // D2-8: договор выставлен в ЭДО и ждёт скана — строка «Прикрепить скан» в «Моих задачах»
      id: 106,
      year: 2026,
      title: "Указательные знаки",
      client: "АО «Тест-Логистика»",
      created_at: "2026-10-23T09:00:00+05:00",
      manager: OTHER_MANAGER,
      total: money("36400000.00"),
      quote: {
        id: 1215,
        number: "КП-2026/119",
        version: 1,
        outgoing: "ИСХ-084/26",
        valid_until: "2026-11-30",
      },
      contract: {
        id: 314,
        number: "ДОГ-2026/106",
        status: "issued_at_operator",
        sent_to_client: true,
        visas: "signed",
        total: money("36400000.00"),
        created_at: "2026-10-24T10:00:00+05:00",
        client_agreed_at: "2026-10-26T15:00:00+05:00",
        signed_at: null,
        has_scan: false,
      },
      invoices: [],
      act: null,
      journal: [
        entry(
          "contract.issued_external",
          "contract",
          "ДОГ-2026/106",
          "Договор выставлен на подписание",
          "2026-10-27T11:00:00+05:00",
          "Демо Бухгалтеров",
        ),
      ],
    },
    {
      // ДП-1: контрагент прислал замечания и свою редакцию (DOCX); ответили двое, мнения разошлись — решает директор
      id: 112,
      year: 2026,
      title: "Упаковочная линия",
      client: "ООО «Восток Пак»",
      created_at: "2026-11-25T09:00:00+05:00",
      manager: OTHER_MANAGER,
      total: money("412800000.00"),
      quote: {
        id: 1230,
        number: "КП-2026/122",
        version: 1,
        outgoing: "ИСХ-088/26",
        valid_until: "2026-12-05",
      },
      contract: {
        id: 330,
        number: "ДОГ-2026/112",
        status: "project",
        sent_to_client: true,
        total: money("412800000.00"),
        created_at: "2026-11-25T11:40:00+05:00",
        client_agreed_at: null,
        signed_at: null,
        has_scan: false,
        remark: {
          id: 1,
          edition: 1,
          received_at: "2026-11-26T10:02:00+05:00",
          author_name: "Ш. Юсупов",
          comment:
            "Бюджет года закрыт, 50 % сразу не проведём. Склад переехал в Чирчик. Пусконаладку просим включить в цену.",
          file_name: "SC-2026-0012 — редакция контрагента.docx",
          has_file: true,
          summary: {
            changed: ["2.2", "3.1"],
            added: ["3.3"],
            removed: ["5.2"],
            total: 4,
            comparable: true,
          },
          items: [
            {
              point: "2.2",
              kind: "changed",
              ours: "Покупатель вносит предоплату 50 % в течение 5 банковских дней с даты подписания договора.",
              theirs:
                "Покупатель вносит предоплату 30 % в течение 5 банковских дней с даты подписания договора.",
              segments: [
                { op: "equal", text: "Покупатель вносит предоплату " },
                { op: "del", text: "50" },
                { op: "ins", text: "30" },
                { op: "equal", text: " % в течение 5 банковских дней с даты подписания договора." },
              ],
            },
            {
              point: "3.1",
              kind: "changed",
              ours: "Место поставки — склад Покупателя, г. Ташкент.",
              theirs: "Место поставки — склад Покупателя, г. Чирчик, ул. Заводская, 7.",
              segments: [
                { op: "equal", text: "Место поставки — склад Покупателя, " },
                { op: "del", text: "г. Ташкент" },
                { op: "ins", text: "г. Чирчик, ул. Заводская, 7" },
                { op: "equal", text: "." },
              ],
            },
            {
              point: "3.3",
              kind: "added",
              ours: "",
              theirs:
                "Поставщик за свой счёт выполняет пусконаладку оборудования на объекте Покупателя.",
              segments: [],
            },
            {
              point: "5.2",
              kind: "removed",
              ours: "За просрочку оплаты Покупатель уплачивает пеню 0,1 % от суммы долга за каждый день, но не более 10 %.",
              theirs: "",
              segments: [],
            },
          ],
          votes: [
            {
              user: { id: 11, name: "Т. Рахимов" },
              agree: true,
              comment: "Чирчик и 15 дней на остаток нас устраивают.",
              at: "2026-11-26T10:40:00+05:00",
            },
            {
              user: { id: 12, name: "Д. Назаров" },
              agree: false,
              comment: "Пеню в п. 5.2 оставляем. Предоплата — не меньше 40 %.",
              at: "2026-11-26T11:15:00+05:00",
            },
          ],
          deciders: [{ id: 12, name: "Д. Назаров" }],
        },
        remark_awaiting: [],
      },
      invoices: [],
      act: null,
      journal: [
        entry(
          "contract.remark_received",
          "contract",
          "ДОГ-2026/112",
          "Получены замечания контрагента",
          "2026-11-26T10:02:00+05:00",
          null,
        ),
      ],
    },
    {
      // «Ждём» с длинным списком: договор готов к отправке клиенту, право шага у двенадцати сотрудников
      id: 113,
      year: 2026,
      title: "Компрессорная станция",
      client: "ООО «Север Инжиниринг»",
      created_at: "2026-11-27T09:00:00+05:00",
      manager: OTHER_MANAGER,
      total: money("96400000.00"),
      quote: {
        id: 1231,
        number: "КП-2026/123",
        version: 1,
        outgoing: "ИСХ-089/26",
        valid_until: "2026-12-10",
      },
      contract: {
        id: 331,
        number: "ДОГ-2026/113",
        status: "project",
        sent_to_client: false,
        total: money("96400000.00"),
        created_at: "2026-11-27T11:00:00+05:00",
        client_agreed_at: null,
        signed_at: null,
        has_scan: false,
        awaiting_who: [
          { id: 200, name: "Т. Рахимов" },
          { id: 201, name: "Д. Назаров" },
          { id: 202, name: "А. Каримова" },
          { id: 203, name: "Б. Юлдашев" },
          { id: 204, name: "Е. Орлова" },
          { id: 205, name: "И. Петров" },
          { id: 206, name: "К. Садыков" },
          { id: 207, name: "Л. Хасанова" },
          { id: 208, name: "М. Абдуллаев" },
          { id: 209, name: "Н. Исмаилова" },
          { id: 210, name: "О. Турсунов" },
          { id: 211, name: "Р. Мирзаева" },
        ],
      },
      invoices: [],
      act: null,
      journal: [],
    },
    {
      // Сравнение редакции: повторяющиеся и вложенные пункты, строки спецификации, длинные слова без пробелов
      id: 114,
      year: 2026,
      title: "Линия сортировки",
      client: "ООО «Юг Логистик»",
      created_at: "2026-11-27T09:30:00+05:00",
      manager: OTHER_MANAGER,
      total: money("58200000.00"),
      quote: {
        id: 1232,
        number: "КП-2026/124",
        version: 1,
        outgoing: "ИСХ-090/26",
        valid_until: "2026-12-10",
      },
      contract: {
        id: 332,
        number: "ДОГ-2026/114",
        status: "project",
        sent_to_client: true,
        total: money("58200000.00"),
        created_at: "2026-11-27T11:30:00+05:00",
        client_agreed_at: null,
        signed_at: null,
        has_scan: false,
        remark: {
          id: 2,
          edition: 1,
          received_at: "2026-11-28T10:00:00+05:00",
          author_name: "Ш. Юсупов",
          comment: "Правки в спецификации и в порядке приёмки.",
          file_name: "SC-2026-0014 — редакция контрагента.docx",
          has_file: true,
          summary: {
            changed: ["2.2", "3"],
            added: ["3.1.2"],
            removed: ["5"],
            total: 5,
            comparable: true,
          },
          items: [
            {
              point: "2.2",
              kind: "changed",
              ours: "Покупатель вносит предоплату 50 % в течение 5 банковских дней с даты подписания договора.",
              theirs:
                "Покупатель вносит предоплату 30 % в течение 5 банковских дней с даты подписания договора.",
              segments: [
                { op: "equal", text: "Покупатель вносит предоплату " },
                { op: "del", text: "50" },
                { op: "ins", text: "30" },
                { op: "equal", text: " % в течение 5 банковских дней с даты подписания договора." },
              ],
            },
            {
              point: "3",
              kind: "changed",
              ours: "1 | Конвейер ленточный КЛ-400 | шт | 4",
              theirs: "1 | Конвейер ленточный КЛ-400 | шт | 6",
              segments: [
                { op: "equal", text: "1 | Конвейер ленточный КЛ-400 | шт | " },
                { op: "del", text: "4" },
                { op: "ins", text: "6" },
              ],
            },
            {
              point: "3",
              kind: "changed",
              ours: "2 | Датчик положения ДП-12/СЕРИЯ-ПОСТАВКИ-2026-00000000000000000001 | шт | 12",
              theirs:
                "2 | Датчик положения ДП-12/СЕРИЯ-ПОСТАВКИ-2026-00000000000000000001 | шт | 16",
              segments: [
                {
                  op: "equal",
                  text: "2 | Датчик положения ДП-12/СЕРИЯ-ПОСТАВКИ-2026-00000000000000000001 | шт | ",
                },
                { op: "del", text: "12" },
                { op: "ins", text: "16" },
              ],
            },
            {
              point: "3.1.2",
              kind: "added",
              ours: "",
              theirs: "Приёмка оборудования проводится в присутствии представителя Покупателя.",
              segments: [],
            },
            {
              point: "5",
              kind: "removed",
              ours: "Неустойка за просрочку поставки не превышает 5 % от стоимости партии.",
              theirs: "",
              segments: [],
            },
          ],
          votes: [],
          deciders: [{ id: 12, name: "Д. Назаров" }],
        },
        remark_awaiting: [{ id: 11, name: "Т. Рахимов" }],
      },
      invoices: [],
      act: null,
      journal: [],
    },
    {
      id: 97,
      year: 2026,
      title: "Насосные агрегаты, этап 1",
      client: "ООО «Демо-Сигнал»",
      created_at: "2026-10-12T11:00:00+05:00",
      manager: MANAGER,
      total: money("89600000.00"),
      quote: {
        id: 1190,
        number: "КП-2026/110",
        version: 1,
        outgoing: "ИСХ-070/26",
        valid_until: "2026-11-10",
      },
      contract: {
        id: 301,
        number: "ДОГ-2026/097",
        status: "signed",
        sent_to_client: true,
        total: money("89600000.00"),
        created_at: "2026-10-14T10:00:00+05:00",
        client_agreed_at: "2026-10-15T10:00:00+05:00",
        signed_at: "2026-10-18T12:00:00+05:00",
        has_scan: true,
      },
      invoices: [invoice(4401, "СЧ-2026/131", "paid", "89600000.00")],
      act: {
        id: 510,
        number: "АКТ-2026/051",
        status: "issued",
        total: money("89600000.00"),
        issued_at: "2026-10-26",
        signed_at: null,
        rejection_reason: "",
        has_scan: false,
      },
      journal: [
        entry(
          "act.issued",
          "act",
          "АКТ-2026/051",
          "Акт выпущен",
          "2026-10-26T09:00:00+05:00",
          "Демо Бухгалтеров",
        ),
        entry(
          "contract.scan_attached",
          "contract",
          "ДОГ-2026/097",
          "Прикреплён скан подписанного договора",
          "2026-10-18T12:00:00+05:00",
          "Демо Бухгалтеров",
        ),
        entry(
          "contract.issued_external",
          "contract",
          "ДОГ-2026/097",
          "Договор выставлен в ЭДО",
          "2026-10-16T10:00:00+05:00",
          "Демо Бухгалтеров",
        ),
        entry(
          "contract.client_agreed",
          "contract",
          "ДОГ-2026/097",
          "Редакция договора согласована клиентом",
          "2026-10-15T10:00:00+05:00",
          "Демо Бухгалтеров",
        ),
      ],
      // Отгружено со склада (ОТГ), к клиенту ещё не доехало: дальше — «В пути» и «Доставлено» (L0-1).
      fulfillment: {
        status: "SHIPPED",
        status_name: "Отгружено",
        expected_delivery_date: "2026-10-25",
        shipped_at: "2026-10-22T10:00:00+05:00",
        delivered_at: null,
        accepted_at: null,
        tracking_number: "TRK-4471",
        carrier: "Демо-Логистика",
        proof_name: null,
      },
      lines: [
        {
          line_no: 1,
          title: "Светофор постоянного света",
          quantity: 8,
          unit: "шт",
          status: "shipped",
          eta: "2026-10-25",
          shipped_at: "2026-10-22T10:00:00+05:00",
          tracking: "TRK-4471",
        },
        {
          line_no: 2,
          title: "Монтаж насосных агрегатов",
          quantity: 1,
          unit: "усл",
          status: "shipped",
          eta: "2026-10-25",
          shipped_at: null,
          tracking: "",
        },
      ],
    },
    {
      // Счёт оплачен, товар отгружен, но не доставлен: акт — после доставки (СЦ-9).
      id: 98,
      year: 2026,
      title: "Светофоры, этап 2",
      client: "ООО «Демо-Сигнал»",
      created_at: "2026-10-13T11:00:00+05:00",
      manager: MANAGER,
      total: money("12800000.00"),
      quote: {
        id: 1195,
        number: "КП-2026/111",
        version: 1,
        outgoing: "ИСХ-071/26",
        valid_until: "2026-11-10",
      },
      contract: {
        id: 302,
        number: "ДОГ-2026/098",
        status: "signed",
        sent_to_client: true,
        total: money("12800000.00"),
        created_at: "2026-10-14T10:00:00+05:00",
        client_agreed_at: "2026-10-15T10:00:00+05:00",
        signed_at: "2026-10-18T12:00:00+05:00",
        has_scan: true,
      },
      invoices: [invoice(4402, "СЧ-2026/132", "paid", "12800000.00")],
      act: null,
      journal: [],
      fulfillment: {
        status: "IN_TRANSIT",
        status_name: "В пути",
        expected_delivery_date: "2026-11-30",
        shipped_at: "2026-11-20T10:00:00+05:00",
        delivered_at: null,
        accepted_at: null,
        tracking_number: "TRK-5120",
        carrier: "Демо-Логистика",
        proof_name: null,
      },
      lines: [],
      // SUPPLY-STUCK: у партнёра нет цены, заказ не создан, резерва нет — позиция держит проект
      missing: [
        { item_id: 9801, title: "Подшипник 6205", quantity: 20, unit: "шт." },
        { item_id: 9802, title: "Кабель ВВГ 3x2.5", quantity: 150, unit: "м" },
      ],
    },
    {
      id: 81,
      year: 2026,
      title: "Кабель СБ",
      client: "ООО «Демо-Кабель»",
      created_at: "2026-10-05T08:30:00+05:00",
      manager: MANAGER,
      total: money("42000000.00"),
      quote: {
        id: 1170,
        number: "КП-2026/104",
        version: 1,
        outgoing: "ИСХ-061/26",
        valid_until: "2026-11-05",
      },
      contract: {
        id: 290,
        number: "ДОГ-2026/081",
        status: "rejected",
        sent_to_client: true,
        total: money("42000000.00"),
        created_at: "2026-10-07T10:00:00+05:00",
        client_agreed_at: null,
        signed_at: null,
        has_scan: false,
      },
      invoices: [],
      act: null,
      journal: [
        entry(
          "contract.rejected",
          "contract",
          "ДОГ-2026/081",
          "Договор отклонён клиентом",
          "2026-10-09T10:00:00+05:00",
          "Демо Бухгалтеров",
          "Неустойка 0,5 % в день слишком велика",
        ),
        entry(
          "contract.sent_to_client",
          "contract",
          "ДОГ-2026/081",
          "Проект договора отправлен клиенту на согласование",
          "2026-10-07T10:30:00+05:00",
          "Демо Бухгалтеров",
        ),
      ],
    },
    {
      id: 72,
      year: 2026,
      title: "Подшипники роликовые",
      client: "ООО «Демо-Трейд»",
      created_at: "2026-09-18T09:00:00+05:00",
      manager: MANAGER,
      total: money("18000000.00"),
      quote: {
        id: 1100,
        number: "КП-2026/090",
        version: 1,
        outgoing: "ИСХ-051/26",
        valid_until: "2026-10-18",
      },
      contract: {
        id: 270,
        number: "ДОГ-2026/072",
        status: "signed",
        sent_to_client: true,
        total: money("18000000.00"),
        created_at: "2026-09-20T10:00:00+05:00",
        client_agreed_at: "2026-09-21T10:00:00+05:00",
        signed_at: "2026-09-24T12:00:00+05:00",
        has_scan: true,
      },
      invoices: [invoice(4300, "СЧ-2026/118", "paid", "18000000.00")],
      act: {
        id: 480,
        number: "АКТ-2026/044",
        status: "signed",
        total: money("18000000.00"),
        issued_at: "2026-10-05",
        signed_at: "2026-10-07T12:00:00+05:00",
        rejection_reason: "",
        has_scan: false,
      },
      journal: [
        entry(
          "project.done",
          "project",
          "",
          "Проект выполнен",
          "2026-10-07T12:00:00+05:00",
          "Демо Бухгалтеров",
        ),
        entry(
          "act.signed",
          "act",
          "АКТ-2026/044",
          "Акт принят заказчиком",
          "2026-10-07T12:00:00+05:00",
          "",
        ),
      ],
    },
  ];
}

const CLIENT_CLAIM: ProjectDeliveryLineRecord = {
  kind: "",
  recorded_by_name: "",
  channel: "phone",
  counterparty_person: "",
  occurred_on: null,
  evidence_name: "",
  claim: "Два светофора пришли с трещиной на корпусе, монтировать их нельзя",
  claimed_at: "2026-10-28T10:15:00+05:00",
  resolution: "",
  resolution_note: "",
  settled_by_name: "",
};

/** CLAIM-LATE-1, снимки: `rt-pf-mock-project-done` = id проекта, акт которого клиент уже принял, — проект выполнен. */
function accepted(list: ProjectState[]): ProjectState[] {
  const id = Number(globalThis.localStorage.getItem("rt-pf-mock-project-done"));
  // CLAIM-LATE-2: по той же сделке клиент сам подал претензию в Кабинете по первой позиции
  const claimed = globalThis.localStorage.getItem("rt-pf-mock-client-claim") !== null;
  const done = list.map((p) =>
    p.id === id && claimed && p.fulfillment
      ? {
          ...p,
          fulfillment: { ...p.fulfillment, status: "DELIVERED", status_name: "Доставлено" },
          lines: (p.lines ?? []).map((line, index) =>
            index === 0
              ? { ...line, status: "disputed", record: CLIENT_CLAIM }
              : { ...line, status: "delivered" },
          ),
        }
      : p,
  );
  return done.map((p) =>
    p.id === id && p.act
      ? { ...p, act: { ...p.act, status: "signed", signed_at: "2026-10-27T10:00:00+05:00" } }
      : p,
  );
}

let projects: ProjectState[] = accepted(seed());
export const readProjects = (): ProjectState[] => projects;

/** Ссылки клиента на документы проектов в Кабинете (ДК-3б): адрес замаскирован, как отдаёт ERP. */
export type MockDocLinkKind = "contract" | "invoice" | "act";
export type MockDocLink = DocumentClientLink;

const docLinkKey = (kind: MockDocLinkKind, id: number) => `${kind}:${String(id)}`;

function seedDocLinks(): Map<string, MockDocLink[]> {
  const link = (
    hint: string,
    sent: string,
    opened: string | null,
    state: MockDocLink["state"] = "active",
  ): MockDocLink => ({
    recipient_hint: hint,
    sent_at: sent,
    first_opened_at: opened,
    last_opened_at: opened,
    expires_at: "2026-12-30T23:59:59+05:00",
    state,
  });
  return new Map<string, MockDocLink[]>([
    [
      docLinkKey("contract", 301),
      [
        link("d***@demo-signal.example", "2026-10-14T10:05:00+05:00", "2026-10-15T09:40:00+05:00"),
        link("b***@demo-signal.example", "2026-10-14T10:05:00+05:00", null),
      ],
    ],
    [
      docLinkKey("invoice", 4401),
      [link("b***@demo-signal.example", "2026-10-19T09:00:00+05:00", null)],
    ],
    [
      docLinkKey("act", 510),
      [link("d***@demo-signal.example", "2026-10-26T09:05:00+05:00", "2026-10-26T14:20:00+05:00")],
    ],
  ]);
}

let docLinks = seedDocLinks();
export const readDocLinks = (kind: MockDocLinkKind, id: number): MockDocLink[] =>
  docLinks.get(docLinkKey(kind, id)) ?? [];
/** Как `resend_due` у ERP: ссылка погашена, и рабочей у этого получателя нет. */
export const withResendDue = (links: MockDocLink[]): MockDocLink[] =>
  links.map((l) => ({
    ...l,
    resend_due:
      (l.state === "revoked" || l.state === "expired") &&
      !links.some((o) => o.recipient_hint === l.recipient_hint && o.state === "active"),
  }));
/** Отзыв как в ERP: гасит все живые ссылки документа; повтор ничего не меняет. */
export function revokeDocLinks(kind: MockDocLinkKind, id: number): MockDocLink[] {
  const next = readDocLinks(kind, id).map((l) =>
    l.state === "active" ? { ...l, state: "revoked" as const } : l,
  );
  docLinks.set(docLinkKey(kind, id), next);
  return next;
}
/** Отправка после отзыва: тому же получателю — новая ссылка, прежняя остаётся отозванной (WAY-OUT-3). */
export function mintDocLink(kind: MockDocLinkKind, id: number): void {
  const links = readDocLinks(kind, id);
  const [last] = links;
  if (!last || links.some((l) => l.state === "active")) return;
  const fresh: MockDocLink = {
    ...last,
    sent_at: new Date().toISOString(),
    first_opened_at: null,
    last_opened_at: null,
    state: "active",
  };
  docLinks.set(docLinkKey(kind, id), [fresh, ...links]);
}
/** ERP `new_link_possible`: the document can still go to the recipient, now or after its next step. */
export function newLinkPossible(p: ProjectState, kind: MockDocLinkKind, id: number): boolean {
  if (kind === "contract") {
    return ["project", "rejected"].includes(p.contract?.status ?? "");
  }
  if (kind === "act") return ["issued", "returned"].includes(p.act?.status ?? "");
  return p.invoices.some((i) => i.id === id && !["cancelled", "to_issue"].includes(i.status));
}
/** Документ в карточке проекта — иначе 404, как у BFF. */
export function ownsDocument(p: ProjectState, kind: MockDocLinkKind, id: number): boolean {
  if (kind === "contract") return p.contract?.id === id;
  if (kind === "act") return p.act?.id === id;
  return p.invoices.some((i) => i.id === id);
}

export function resetProjects(): void {
  projects = accepted(seed());
  docLinks = seedDocLinks();
}
export function writeProject(next: ProjectState): void {
  projects = projects.map((p) => (p.id === next.id ? next : p));
}
export function findProject(ref: string): ProjectState | undefined {
  const text = decodeURIComponent(ref).trim();
  if (/^\d+$/.test(text)) return projects.find((p) => p.id === Number(text));
  const found = /^(?:ПР|ЗВ)-(\d{4})-(\d+)$/i.exec(text);
  if (!found) return undefined;
  return projects.find((p) => p.id === Number(found[2]) && p.year === Number(found[1]));
}

export const numberOf = (p: Pick<ProjectState, "id" | "year">, prefix = "ПР"): string =>
  `${prefix}-${String(p.year)}-${String(p.id).padStart(3, "0")}`;

// --- производные значения (как в ERP) --------------------------------------------------------------------

export function isDone(p: ProjectState): boolean {
  const billable = p.invoices.filter((i) => i.status !== "to_issue" && i.status !== "cancelled");
  if (billable.length === 0 || billable.some((i) => i.status !== "paid")) return false;
  return p.act !== null && p.act.status === "signed";
}

export function stepOf(p: ProjectState): ProjectRow["step"] {
  if (isDone(p)) return "DONE";
  return p.contract?.status === "signed" ? "PAYMENT" : "CONTRACT";
}

export function clientStatusOf(p: ProjectState): ProjectRow["client_status"] {
  const step = stepOf(p);
  if (step === "DONE") return "done";
  if (step === "CONTRACT") {
    const status = p.contract?.status;
    if (status === "client_agreed" || status === "issued_at_operator") return "contract_signing";
    // «Согласуйте редакцию» — только пока проект у клиента; нет договора, не отправлен, отклонён — готовит продавец (СЦ-8).
    return p.contract?.sent_to_client && status !== "rejected"
      ? "contract_review"
      : "contract_preparing";
  }
  if (p.act?.status === "issued" && p.act.sent_to_client_on !== null) return "awaiting_acceptance";
  if (
    p.invoices.some(
      (i) => i.status !== "paid" && i.status !== "to_issue" && i.status !== "cancelled",
    )
  ) {
    return "awaiting_payment";
  }
  return "fulfilling";
}

export function problemsOf(p: ProjectState): ProjectRow["problems"] {
  const problems: ProjectRow["problems"] = [];
  if (!p.contract) problems.push("no_contract");
  else if (p.contract.status === "rejected") problems.push("contract_rejected");
  if (p.act?.status === "returned") problems.push("act_returned");
  if (p.invoices.some((i) => i.status === "overdue")) problems.push("invoice_overdue");
  return problems;
}

function visasBlocker(
  visas: NonNullable<MutableContract["visas"]> | "collected",
): ProjectContractSendBlocker | null {
  const base = { remark: "", settings_link: false, missing_permissions: [] as string[] };
  switch (visas) {
    case "none":
      return {
        ...base,
        code: "visas_not_requested",
        message:
          "Нужны визы: сначала отправьте договор «На подпись», после виз его можно отправить клиенту.",
        missing: [],
      };
    case "pending":
      return {
        ...base,
        code: "visas_pending",
        message: "Нужны визы: бухгалтер, юрист",
        missing: ["бухгалтер", "юрист"],
        missing_permissions: ["approvals.visa_finance", "approvals.visa_legal"],
      };
    case "collecting":
      // запрос открыт, проекция виз ещё не пришла (событие в пути): ролей в причине нет
      return { ...base, code: "visas_pending", message: "Визы собираются.", missing: [] };
    case "returned":
      return {
        ...base,
        code: "visas_returned",
        message: "Визы возвращены: бухгалтер. Нет графика платежей",
        missing: ["бухгалтер"],
        missing_permissions: ["approvals.visa_finance"],
        remark: "Нет графика платежей",
      };
    case "no_holder":
      return {
        ...base,
        code: "no_visa_holder",
        message:
          "Нет сотрудника для визы: юрист. Назначьте роль в настройках и отправьте договор «На подпись» снова.",
        missing: ["юрист"],
        missing_permissions: ["approvals.visa_legal"],
        settings_link: true,
        // WAY-1b: кто может назначить роль — правило выдачи ERP (имя и должность)
        who_can: [{ name: "Дарья Директорова", position: "Директор" }],
      };
    default:
      return null;
  }
}

function templateBlocker(code: "CONTRACT_DEVIATION_PENDING" | "CONTRACT_NEEDS_OUR_SIGNATURE") {
  return {
    code,
    message:
      code === "CONTRACT_DEVIATION_PENDING"
        ? "Отступление от шаблона ждёт решения: отправить договор клиенту можно после него."
        : "Нужна наша подпись: по правилам компании договор уходит клиенту подписанным.",
    missing: [] as string[],
    missing_permissions: [] as string[],
    remark: "",
    settings_link: false,
  };
}

/**
 * ОДНА проверка «можно ли отправить проект клиенту» (как `contract_flow.send_blocker` ERP); `null` — можно.
 * По утверждённому шаблону без отступления виз нет, мешает только наша подпись; отступление на решении — своя причина;
 * одобренное отступление и договор вне шаблона идут по визам маршрута (Х-1).
 */
export function sendBlockerOf(c: MutableContract): ProjectContractSendBlocker | null {
  if (c.sent_to_client || c.status !== "project") return null;
  const tpl = c.template;
  if (!tpl) return visasBlocker(c.visas ?? "collected");
  if (tpl.deviation === "requested") return templateBlocker("CONTRACT_DEVIATION_PENDING");
  if (tpl.deviation === "approved") {
    const visas = visasBlocker(c.visas ?? "none");
    if (visas) return visas;
  }
  return tpl.signed_ours_at === null ? templateBlocker("CONTRACT_NEEDS_OUR_SIGNATURE") : null;
}

/** Подписант компании в моке: имя приходит из EDS вместе с подписью (`signer_name` запроса). */
/** Время подписи нашей стороны в моках (`signing_signed_at`). */
export const MOCK_SIGNED_AT = "2026-11-21T09:30:00Z";
export const MOCK_SIGNER = "Рахимов А., директор";

/**
 * ДОГОВОР-ПОДПИСЬ: шаг пути подписи по визам запроса (как `contract_visas.signing_state` ERP), а не по отсутствию блокировки:
 * договор по шаблону без отступления `send_blocker` визам не проверяет, но запрос идёт через визы EDS. Нет запроса (`none`),
 * визы возвращены или некому поставить (запрос закрыт отказом) — шаг «черновик».
 */
export function signingStateOf(c: MutableContract): "visas" | "on_signature" | "signed" | null {
  // Факт запроса не зависит от статуса: клиент мог согласовать редакцию до или после нашей подписи (любой порядок)
  // прежние проекты без поля: у отправленных запроса нет, у не отправленных вне шаблона визы собраны (как `sendBlockerOf`)
  switch (c.visas ?? (c.template || c.sent_to_client ? "none" : "collected")) {
    case "pending":
    case "collecting":
      return "visas";
    case "collected":
      return "on_signature";
    case "signed":
      return "signed";
    default:
      return null;
  }
}

/** ДП-1: замечания контрагента как их отдаёт ERP: «ждём ответ» и разногласие считаются из ответов, действия — по правам. */
export function remarkOf(c: MutableContract, writer: boolean): ProjectContractRemark | null {
  if (!c.remark || c.status !== "project") return null;
  const awaiting = c.remark_awaiting ?? [];
  const dispute = awaiting.length === 0 && c.remark.votes.some((v) => !v.agree);
  const deciders = c.remark.deciders;
  return {
    ...c.remark,
    on_behalf: c.remark_on_behalf ?? null,
    awaiting,
    dispute,
    actions: writer ? (deciders.length > 0 ? ["vote", "decide"] : ["vote"]) : [],
  };
}

/** КОНТРАКТ-РОЛИ: наша подпись стоит — подписал уполномоченный (запрос подписан) или подпись от компании до отправки. */
export function signedByUs(c: MutableContract): boolean {
  return (
    c.signed_before_send === true ||
    signingStateOf(c) === "signed" ||
    (c.template?.signed_ours_at ?? null) !== null
  );
}

/** Чего ждёт сделка по договору (как `projects.awaiting_step` ERP); имена — демо-сотрудники с правом шага. */
export function awaitingOf(c: MutableContract | null): ProjectAwaiting | null {
  const step = stepAwaited(c);
  // Как сервер: поле есть всегда, без остановки подписи — `null` (SIGN-DEPUTY-2)
  return step && { ...step, block: step.block ?? null };
}

function stepAwaited(c: MutableContract | null): ProjectAwaiting | null {
  if (!c) return null;
  if (c.mock_awaiting) return c.mock_awaiting;
  const holders = c.awaiting_who ?? [ACCOUNTANT, DIRECTOR];
  // CONTRACT-TURN-1: as ERP, whose turn it is comes before the status
  if (c.our_turn) return { waits_for: c.our_turn, who: holders };
  if (c.status === "project" && c.sent_to_client) return { waits_for: "client", who: [] };
  if (c.status === "project") {
    // черновик: шаг из той же проверки отправки, что и кнопка «Отправить клиенту» (`projects._draft_step` ERP)
    const code = sendBlockerOf(c)?.code ?? null;
    if (code === null) return { waits_for: "send_to_client", who: holders };
    if (code === "CONTRACT_NEEDS_OUR_SIGNATURE") return { waits_for: "sign_ours", who: holders };
    if (code === "CONTRACT_DEVIATION_PENDING") return { waits_for: "deviation", who: [DIRECTOR] };
    if (code === "visas_pending") return { waits_for: "visas", who: [ACCOUNTANT] };
    return { waits_for: "request_signing", who: holders };
  }
  if (c.status === "client_agreed" || c.status === "issued_at_operator") {
    if (signedByUs(c)) return { waits_for: "mark_signed", who: holders };
    const state = signingStateOf(c);
    if (state === "visas") return { waits_for: "visas", who: [ACCOUNTANT] };
    if (state === "on_signature") return { waits_for: "sign", who: [DIRECTOR] };
    return { waits_for: "request_signing", who: holders };
  }
  return null;
}

export const MOCK_WHO_CAN: ProjectWhoCan = {
  request_signing: [ACCOUNTANT, DIRECTOR],
  mark_signed: [ACCOUNTANT, DIRECTOR],
  issue_act: [ACCOUNTANT],
  create_invoice: [ACCOUNTANT],
  mark_delivery: [STOREKEEPER],
  supply: [STOREKEEPER],
};

/** Действия по договору, доступные сейчас: допустимо из статуса (таблица ERP) и разрешено правами (`full` — директор, бухгалтер). */
export function contractActions(c: MutableContract, writer: boolean): ProjectContractActionsItem[] {
  if (!writer) return [];
  switch (c.status) {
    case "project":
      // DOC-CANCEL: «Отменить договор» — пока он не подписан (в карточке ERP это отдельный список, SPA видит общий)
      if (c.sent_to_client) return ["client_agreed", "reject", "withdraw"];
      return sendBlockerOf(c) ? ["withdraw"] : ["send_to_client", "withdraw"];
    case "client_agreed":
    case "issued_at_operator":
      // SIGN-ORDER-2: принятой редакции клиента нет в тексте — сначала новая редакция
      if (c.agreed_remark) return ["reject", "revise", "withdraw"];
      // «Ожидает подписания»: скан или заметка (ДП-1) — только когда наша подпись уже стоит (КОНТРАКТ-РОЛИ)
      return signedByUs(c)
        ? ["reject", "attach_scan", "mark_signed", "withdraw"]
        : ["reject", "withdraw"];
    case "rejected":
      return ["revise", "withdraw"];
    default:
      return [];
  }
}

/**
 * Блок «договор по шаблону» из фактов (как `crm/services/contract_templates.py`): путь — собран, наша подпись, в Кабинете,
 * подписан обеими; визы нужны только с отступлением. «Что мешает отправить» — одна `sendBlockerOf` (как ERP).
 */
export function templateOf(
  c: MutableContract,
  writer: boolean,
  approver: boolean,
): ProjectContractTemplate | null {
  const tpl = c.template;
  if (!tpl) return null;
  const draft = c.status === "project" && !c.sent_to_client;
  const keys = [
    { key: "assembled", done: true, at: c.created_at },
    { key: "our_signature", done: tpl.signed_ours_at !== null, at: tpl.signed_ours_at },
    { key: "in_cabinet", done: c.sent_to_client, at: c.sent_to_client ? c.created_at : null },
    { key: "signed_both", done: c.status === "signed", at: c.signed_at },
  ] as const;
  let current = false;
  const steps = keys.map((step) => {
    const state: "done" | "current" | "next" = step.done ? "done" : current ? "next" : "current";
    if (!step.done) current = true;
    return { key: step.key, state, at: step.at };
  });
  // SIGN-DEPUTY-3: `localStorage["rt-pf-mock-sign-ours-blocked"]` — the open request still waits for visas
  const blocked = window.localStorage.getItem("rt-pf-mock-sign-ours-blocked")
    ? "Договор на визах: подписать от компании можно, когда визы поставят. Если ждать нельзя, визирующий может вернуть договор с замечанием — запрос подписи закроется."
    : "";
  const actions: ProjectContractTemplate["actions"] = [];
  if (draft && writer) {
    if (tpl.signed_ours_at === null && !blocked) actions.push("sign_ours");
    if (tpl.deviation !== "requested") actions.push("request_deviation");
  }
  if (draft && tpl.deviation === "requested" && approver) actions.push("decide_deviation");
  return {
    id: tpl.id,
    name: tpl.name,
    edition: tpl.edition,
    deviation: tpl.deviation,
    deviation_text: tpl.deviation_text,
    visas_required: tpl.deviation === "requested" || tpl.deviation === "approved",
    steps,
    actions,
    sign_ours_blocked: blocked,
  };
}

/**
 * ДС-1: срок подписанного договора — как ERP (`contract_term.term_card`): до 31 декабря года подписания, продлится сам,
 * отказаться можно за 30 дней до конца; отказ или продление соглашением меняют `term_declined_by` и `term_until`.
 */
export function termOf(c: MutableContract, writer: boolean): ProjectContractTerm | null {
  if (c.status !== "signed" || !c.signed_at) return null;
  const from = c.signed_at.slice(0, 10);
  const until = c.term_until ?? `${from.slice(0, 4)}-12-31`;
  const notice = new Date(`${until}T00:00:00Z`);
  notice.setUTCDate(notice.getUTCDate() - 30);
  const declined = c.term_declined_by ?? null;
  return {
    state: declined ? "ends" : "renews",
    rule: "calendar_year",
    renewal: "auto",
    valid_from: from,
    valid_until: until,
    last_notice_date: notice.toISOString().slice(0, 10),
    notice_days: 30,
    renewals_count: c.term_until ? 1 : 0,
    foreign: false,
    declined_by: declined,
    declined_at: declined ? c.signed_at : null,
    declined_on_behalf: declined === "client" ? (c.term_on_behalf ?? null) : null,
    record_actions: !writer
      ? []
      : declined === "client"
        ? ["record_client_restore"]
        : declined
          ? []
          : ["record_client_decline"],
    template_edition: c.template?.edition ?? null,
    newer_edition: null,
    confidentiality_years: null,
    trade_secret_indefinite: false,
    // Same rule as ERP term_card: only a company refusal is reversed by the company itself.
    actions: !writer
      ? []
      : declined === "company"
        ? ["restore_renewal", "renew"]
        : declined
          ? ["renew"]
          : ["decline_renewal"],
  };
}

export function actActions(a: MutableAct, writer: boolean): ProjectActActionsItem[] {
  if (!writer) return [];
  if (a.status === "issued") return ["attach_scan", "mark_accepted", "return", "cancel"];
  if (a.status === "returned") return ["reissue", "cancel"];
  return [];
}

function cancelledOf(p: ProjectState, kind: "invoice" | "act"): ProjectCancelledDocument[] {
  return (p.cancelled ?? [])
    .filter((c) => c.kind === kind)
    .map((c) => ({
      id: c.id,
      number: c.number,
      status: "cancelled" as const,
      total: c.total,
      cancelled_at: c.at,
      reason: c.reason,
    }));
}

function historyOf(p: ProjectState, document: "contract" | "act"): ProjectJournalEntry[] {
  return p.journal.filter((e) => e.document === document);
}

export function toRow(p: ProjectState): ProjectRow {
  const c = p.contract;
  const live = p.invoices.filter((i) => i.status !== "cancelled");
  const last = live.length > 0 ? live[live.length - 1] : undefined;
  const fulfillmentEta = p.fulfillment?.expected_delivery_date ?? null;
  return {
    number: numberOf(p),
    request_number: numberOf(p, "ЗВ"),
    title: p.title,
    client_name: p.client,
    ...clientRefOf(p.client),
    step: stepOf(p),
    client_status: clientStatusOf(p),
    total: p.total,
    due_date: fulfillmentEta,
    manager: p.manager,
    responsible: p.manager,
    documents: {
      quote: {
        id: p.quote.id,
        number: p.quote.number,
        status: "accepted",
        version: p.quote.version,
      },
      contract: c
        ? {
            id: c.id,
            number: c.number,
            status: c.status,
            sent_to_client: c.sent_to_client,
            // как `_contract_ref` ERP: в списке шаг подписи только у ещё не отправленных клиенту, в карточке — всегда
            signing_state: c.sent_to_client && c.status === "project" ? null : signingStateOf(c),
            signed_by_us: signedByUs(c),
            send_blocker_code: sendBlockerOf(c)?.code ?? null,
            our_turn: c.our_turn ?? null,
            our_turn_mine: c.our_turn === "answer_remarks",
          }
        : null,
      invoice: last
        ? { id: last.id, number: last.number, status: last.status, count: live.length }
        : null,
      act: p.act
        ? {
            id: p.act.id,
            number: p.act.number,
            status: p.act.status,
            has_scan: p.act.has_scan,
            sent_to_client: p.act.sent_to_client_on !== null,
          }
        : null,
    },
    problems: problemsOf(p),
    created_at: p.created_at,
  };
}

/** Акт — после доставки (СЦ-9): исполнение «Доставлено» или «Принято» — как `billing.act_not_delivered` ERP. */
export function actDelivered(p: ProjectState): boolean {
  // e2e окна «Отправка» акта: товар считается доставленным без отметок склада (`rt-pf-mock-act-delivered`)
  if (typeof window !== "undefined" && window.localStorage.getItem("rt-pf-mock-act-delivered")) {
    return true;
  }
  return ["DELIVERED", "ACCEPTED"].includes(p.fulfillment?.status ?? "");
}

/** Описание «Клиент получит» — как ERP (`portal.services.auto_messages`): получатель и каналы решает сервер. */
export function receives(
  code: string,
  title: string,
  pdf: boolean,
  letter: boolean = pdf,
): ClientReceives {
  return {
    code,
    title,
    attachment_pdf: pdf,
    recipients: [
      {
        name: "Азамат Тестов",
        address: "azamat@client.example",
        // как отдаёт ERP: письмо с документом и та же ссылка в мессенджер, если контакт подключён; отгрузка и доставка —
        // письмо, Кабинет и бот CRM «если клиент подключён» (ERP не знает связи), прочие смены поставки — без письма
        channels: letter
          ? ["email", "cabinet", "telegram_if_connected"]
          : ["cabinet", "telegram_if_connected"],
      },
    ],
    reaches_nobody: false,
  };
}

/** OUT-A2: отметка только в Кабинете (как отдаёт ERP для «ждёт вашей подписи» и «подписан»). */
function cabinetMark(code: string, title: string): ClientReceives {
  return {
    code,
    title,
    attachment_pdf: false,
    recipients: [
      { name: "Азамат Тестов", address: "azamat@client.example", channels: ["cabinet"] },
    ],
    reaches_nobody: false,
  };
}

/** Какие действия договора ставят отметку в Кабинете клиента (как `_cabinet_marks` ERP). */
function cabinetMarks(c: MutableContract | null, writer: boolean) {
  const none = {
    client_agreed: null,
    request_signing: null,
    record_original: null,
  };
  if (!c) return none;
  const wait = cabinetMark("contract_your_signature", `Договор ${c.number} ждёт вашей подписи`);
  const open = writer && !["signed", "cancelled", "rejected"].includes(c.status);
  const ours = signedByUs(c);
  const toSign = c.status === "client_agreed" || c.status === "issued_at_operator";
  return {
    ...none,
    client_agreed: ours && contractActions(c, writer).includes("client_agreed") ? wait : null,
    request_signing:
      !ours && (["visas", "on_signature"].includes(signingStateOf(c) ?? "") || (writer && toSign))
        ? wait
        : null,
    record_original: open
      ? cabinetMark("contract_signed", `Договор ${c.number} подписан обеими сторонами`)
      : null,
  };
}

/** CONTRACT-TERMS-2, снимки: текст условий у проекта договора — одобренный или без решения «Права». */
function extraTermsOf(): ProjectContract["extra_terms"] {
  const notes = window.localStorage.getItem("rt-pf-mock-contract-notes");
  if (!notes) return null;
  const text = "Оплата в течение 30 дней после поставки";
  return {
    deviation: notes === "approved" ? "approved" : "none",
    text: notes === "approved" ? text : "",
    current: text,
    approved: notes === "approved",
    printed: notes !== "unprinted",
    allowed: true,
    needed: false,
    deciders: [],
    actions: ["request_deviation"],
  };
}

/** WAY-3, снимки: где находится товар проекта, у которого отгрузки со склада ещё не было. */
function supplyStage(source: ProjectState): ProjectState {
  let p = source;
  // OUT-A2, снимки: наша подпись уже стоит, а клиент редакцию ещё не согласовал
  if (window.localStorage.getItem("rt-pf-mock-signed-by-us") && p.contract) {
    p = { ...p, contract: { ...p.contract, visas: "signed" } };
  }
  // CONTRACT-TURN-2, снимки: подписали от компании до отправки (без кода проверки), клиент согласовал
  if (window.localStorage.getItem("rt-pf-mock-signed-before-send") && p.contract) {
    p = {
      ...p,
      contract: {
        ...p.contract,
        status: "client_agreed",
        sent_to_client: true,
        visas: "none",
        signed_before_send: true,
        client_agreed_at: "2026-11-26T11:20:00+05:00",
        signed_at: null,
      },
    };
  }
  // CONTRACT-TURN-1, снимки: редакцию клиента приняли до того, как принятие стало снимать нашу подпись
  if (window.localStorage.getItem("rt-pf-mock-agreed-still-signed") && p.contract) {
    p = {
      ...p,
      contract: {
        ...p.contract,
        status: "client_agreed",
        sent_to_client: true,
        visas: "signed",
        client_agreed_at: "2026-11-26T11:20:00+05:00",
        signed_at: null,
        our_turn: "new_edition",
        agreed_remark: {
          id: 1,
          edition: 1,
          received_at: "2026-11-26T09:00:00+05:00",
          author_name: "Каримов А.",
          comment: "Замените пункт 2.2: срок поставки 45 дней.",
          file_name: "",
          has_file: false,
          summary: { changed: [], added: [], removed: [], total: 0, comparable: false },
          items: [],
          votes: [],
          awaiting: [],
          deciders: [],
          dispute: false,
          actions: [],
        },
      },
    };
  }
  // WAY-3, снимки: товар проекта принят и лежит в резерве — отгрузки со склада ещё не было
  if (window.localStorage.getItem("rt-pf-mock-goods-reserved") && p.fulfillment) {
    p = {
      ...p,
      missing: [],
      fulfillment: {
        ...p.fulfillment,
        status: "PENDING",
        shipped_at: null,
        goods_not_shipped: true,
      },
    };
  }
  // SHIP-NEXT-1, снимки: товар в резерве, а договор ещё на подписании — отгружать рано
  if (window.localStorage.getItem("rt-pf-mock-contract-needed")) {
    p = {
      ...p,
      missing: [],
      lines: [],
      fulfillment: null,
      delivery_step: { wait: "shipment", order: null },
      contract: p.contract && { ...p.contract, status: "client_agreed", signed_at: null },
    };
  }
  // SHIP-NEXT-1, снимки: договор подписан, а счёт ещё черновик — отгружать рано
  if (window.localStorage.getItem("rt-pf-mock-invoice-needed")) {
    p = {
      ...p,
      missing: [],
      lines: [],
      fulfillment: null,
      invoices: p.invoices.map((item) => ({ ...item, status: "to_issue" as const })),
    };
  }
  // SHIP-NEXT-1, снимки: ушла только часть товара — двумя отгрузками
  if (window.localStorage.getItem("rt-pf-mock-goods-partial") && p.fulfillment) {
    p = {
      ...p,
      missing: [],
      trackings: ["TRK-2026-118", "TRK-2026-131"],
      fulfillment: {
        ...p.fulfillment,
        status: "PENDING",
        shipped_at: null,
        tracking_number: "",
        goods_not_shipped: true,
      },
      lines: (p.lines ?? []).map((line) => ({
        ...line,
        status: "assembling" as const,
        // как сервер: количество есть только у товара из каталога, у услуги — нет
        shipped_quantity: line.unit.startsWith("усл")
          ? null
          : Math.floor((line.quantity ?? 0) * 0.7),
      })),
    };
  }
  // SHIP-NEXT-2, снимки: товар доставлен клиенту, приёмки ещё нет
  if (window.localStorage.getItem("rt-pf-mock-goods-delivered") && p.fulfillment) {
    p = {
      ...p,
      missing: [],
      fulfillment: {
        ...p.fulfillment,
        status: "DELIVERED",
        status_name: "Доставлено",
        delivered_at: "2026-10-25T10:00:00+05:00",
      },
      lines: (p.lines ?? []).map((line) => ({ ...line, status: "delivered" as const })),
    };
  }
  // WAY-3, снимки: заказ партнёру подтверждён, товар ещё не принят
  if (window.localStorage.getItem("rt-pf-mock-goods-ordered") && p.fulfillment) {
    const order = `ЗП-${String(new Date().getFullYear())}-028`;
    p = {
      ...p,
      missing: [],
      delivery_step: { wait: "receipt", order },
      fulfillment: {
        ...p.fulfillment,
        status: "PENDING",
        shipped_at: null,
        goods_not_shipped: true,
      },
    };
  }
  return p;
}

/** e2e OUT-C2: the goods have not left yet, so «В пути» is the first message about the shipment. */
function beforeShipment(p: ProjectState): ProjectState {
  const pending =
    typeof window !== "undefined" && window.localStorage.getItem("rt-pf-mock-shipment-pending");
  if (!pending || !p.fulfillment) return p;
  return {
    ...p,
    fulfillment: {
      ...p.fulfillment,
      status: "PENDING",
      status_name: "Ожидает отгрузки",
      shipped_at: null,
    },
  };
}

/** As ERP (`notice_sources.delivery_stage`): a letter goes once per stage, later moves stay in the Cabinet. */
function deliveryReceives(p: ProjectState, stage: "shipped" | "delivered"): ClientReceives | null {
  if (!p.fulfillment) return null;
  const status = p.fulfillment.status ?? "";
  const news =
    stage === "shipped" ? status === "PENDING" : !["DELIVERED", "ACCEPTED"].includes(status);
  const title = !news
    ? `Изменился статус поставки по проекту ${numberOf(p)}`
    : `Заказ по проекту ${numberOf(p)} ${stage === "shipped" ? "отгружен" : "доставлен"}`;
  return receives("delivery_status_changed", title, false, news);
}

/** Как ERP `signing_refusal`: код отказа «На подпись» по состоянию документа; пусто — кнопка есть. */
function signing(refusal: string): { can_request_signing: boolean; signing_refusal: string } {
  return { can_request_signing: refusal === "", signing_refusal: refusal };
}

/** Like the ERP and the BFF: sending an invoice needs the billing right and the full «Счета и оплаты» section. */
function mayBill(): boolean {
  const session = readSession();
  return session !== null && buildMe(session)?.resources["eds.payments"] === "full";
}

export function toCard(
  source: ProjectState,
  writer: boolean,
  marker = false,
  approver = false,
): ProjectCard {
  const p = supplyStage(beforeShipment(source));
  const c = p.contract;
  const a = p.act;
  const issuable = p.invoices.some((i) =>
    ["issued", "partial", "paid", "overdue"].includes(i.status),
  );
  return {
    ...toRow(p),
    quote: {
      id: p.quote.id,
      number: p.quote.number,
      status: "accepted",
      version: p.quote.version,
      outgoing_number: p.quote.outgoing,
      valid_until: p.quote.valid_until,
      // сумма КП без НДС (12 %): из неё форма «Выставить счёт» берёт предзаполнение
      total_excl_vat: money((Number(p.total.amount) / 1.12).toFixed(2)),
    },
    contract: c
      ? {
          id: c.id,
          number: c.number,
          status: c.status,
          sent_to_client: c.sent_to_client,
          total: c.total,
          created_at: c.created_at,
          client_agreed_at: c.client_agreed_at,
          signed_at: c.signed_at,
          has_pdf: true,
          has_scan: c.has_scan,
          our_turn: c.our_turn ?? null,
          agreed_remark: c.agreed_remark ?? null,
          ...signing(
            c.agreed_remark && !signedByUs(c)
              ? "AGREED_EDITION_OUTSIDE"
              : c.status === "cancelled"
                ? "DOCUMENT_CLOSED"
                : c.status === "signed" || c.status === "rejected" || c.agreed_remark
                  ? "ALREADY_SIGNED"
                  : signedByUs(c) && (c.sent_to_client || c.status !== "project")
                    ? "SIGNED_BY_US"
                    : "",
          ),
          actions: contractActions(c, writer),
          template: templateOf(c, writer, approver),
          extra_terms: extraTermsOf(),
          term: termOf(c, writer),
          remark: remarkOf(c, writer),
          // КЛИЕНТ-ЗАМЕЧАНИЯ: «Записать замечания клиента» — пока договор у клиента и замечаний на согласовании нет
          record_actions:
            writer && c.status === "project" && c.sent_to_client && !c.remark
              ? ["record_remark"]
              : [],
          original_actions:
            writer && c.status !== "signed" && c.status !== "cancelled" && c.status !== "rejected"
              ? ["record_original"]
              : [],
          paper_original: c.paper ?? null,
          send_blocker: sendBlockerOf(c),
          signing_state: signingStateOf(c),
          signed_by_us: signedByUs(c),
          signing_signer: signingStateOf(c) === "signed" ? MOCK_SIGNER : "",
          signing_signed_at: signingStateOf(c) === "signed" ? MOCK_SIGNED_AT : null,
          client_reachable: c.sent_to_client ? !c.unreachable : null,
          can_resend: writer && c.status === "project" && c.sent_to_client,
          history: historyOf(p, "contract"),
        }
      : null,
    awaiting: awaitingOf(c ?? null),
    deputy_visas: c?.mock_deputy_visas ?? [],
    who_can: MOCK_WHO_CAN,
    client_receives: {
      ...cabinetMarks(c ?? null, writer),
      send_contract:
        c && contractActions(c, writer).includes("send_to_client")
          ? receives("letter.contract", `Договор № ${c.number} на согласование`, true)
          : null,
      sign_contract: null,
      decline_renewal: null,
      renew_by_agreement: null,
      remark_accept: null,
      remark_vote: null,
      remark_answer: null,
      issue_act:
        writer && !a && issuable && actDelivered(p)
          ? receives("act_issued", "Акт ждёт вашего ответа", true)
          : null,
      mark_in_transit: deliveryReceives(p, "shipped"),
      mark_delivery: deliveryReceives(p, "delivered"),
      change_delivery_term:
        p.fulfillment && !p.fulfillment.delivered_at
          ? receives(
              "delivery_eta_changed",
              `Изменился срок поставки по проекту ${numberOf(p)}`,
              false,
            )
          : null,
    },
    can_create_contract: writer && c === null,
    // DOC-CANCEL: счёт без оплат отменяется (ERP: `finance.invoice`); отменённый остаётся строкой «Отменён»
    invoices: p.invoices.map((i) => ({
      ...i,
      // OUT-D: тот же флаг сценария, что у ссылок счёта
      not_delivered:
        i.status !== "cancelled" && window.localStorage.getItem("rt-pf-mock-link-failed") === "on",
      actions: writer && ["to_issue", "issued", "overdue"].includes(i.status) ? ["cancel"] : [],
      can_send: mayBill() && !["to_issue", "cancelled"].includes(i.status),
      mail:
        i.status !== "cancelled" && i.sent_to_client
          ? letterMail(i.sent_to_client_on ?? null)
          : null,
      // ERP: «На подпись» принимает только выставленный счёт
      ...signing(i.status === "to_issue" ? "NOT_ISSUED" : ""),
    })),
    cancelled_invoices: cancelledOf(p, "invoice"),
    cancelled_acts: cancelledOf(p, "act"),
    // ERP: выставить счёт может только тот, кто ведёт счета (`finance.invoice`), а не любой пишущий в проект
    can_create_invoice: writer && mayBill() && stepOf(p) !== "DONE",
    act: a
      ? {
          id: a.id,
          number: a.number,
          status: a.status,
          total: a.total,
          issued_at: a.issued_at,
          signed_at: a.signed_at,
          rejection_reason: a.rejection_reason,
          has_pdf: true,
          has_scan: a.has_scan,
          sent_to_client: a.sent_to_client_on !== null,
          sent_to_client_on: a.sent_to_client_on === undefined ? a.issued_at : a.sent_to_client_on,
          can_send: writer && a.status === "issued",
          mail:
            a.sent_to_client_on !== null
              ? letterMail((a.sent_to_client_on ?? a.issued_at)?.slice(0, 10) ?? null)
              : null,
          ...signing(
            a.status === "issued" ? "" : a.status === "signed" ? "ALREADY_SIGNED" : "NOT_ISSUED",
          ),
          actions: actActions(a, writer),
          history: historyOf(p, "act"),
        }
      : null,
    act_blocker: !writer
      ? "forbidden"
      : a
        ? "act_exists"
        : !issuable
          ? "no_invoice"
          : actDelivered(p)
            ? null
            : "not_delivered",
    fulfillment: fulfillmentOf(p, marker),
    can_mark_delivery: marker,
    delivery_wait: deliveryWaitOf(p, issuable),
    delivery_closing: deliveryClosingOf(p),
    delivery_needs_contract: Boolean(window.localStorage.getItem("rt-pf-mock-contract-needed")),
    delivery_can_act:
      !window.localStorage.getItem("rt-pf-mock-contract-needed") &&
      deliveryCanAct(p, issuable, writer, marker),
    delivery_order: p.delivery_step?.order ?? null,
    delivery_mark: deliveryMarkOf(p),
    shipment_trackings: p.trackings ?? [],
    missing_items: (p.missing ?? []).map((item) => ({
      ...item,
      actions: marker ? ["order"] : [],
    })),
    delivery_lines: (p.lines ?? []).map(({ record, ...line }) => ({
      ...line,
      shipped_quantity: line.shipped_quantity ?? null,
      actions: !marker
        ? []
        : line.status === "delivered"
          ? ["accept", "claim"]
          : line.status === "disputed"
            ? ["settle"]
            : [],
      client_record: record ?? null,
    })),
    journal: p.journal,
  };
}

export { person };
