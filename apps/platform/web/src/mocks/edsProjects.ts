import { HttpResponse, http } from "msw";

import type {
  ProjectAwaiting,
  ProjectDeputyVisa,
  ClientOnBehalfSource,
  OutboxWindow,
  ProjectActActionIn,
  ProjectContractActionIn,
  ProjectDeliveryLineRecord,
  ProjectInvoice,
  ProjectJournalEntry,
  ProjectPage,
  ProjectRow,
  ProjectStage,
} from "../shared/api/generated/model";
import { addMockSigningStep } from "./edsSigning";
import {
  type MockDocLinkKind,
  type MockLine,
  actDelivered,
  DELIVERY_FROM,
  MOCK_SIGNER,
  MOCK_STAFF_ID,
  type ProjectState,
  findProject,
  newLinkPossible,
  isDone,
  numberOf,
  ownsDocument,
  problemsOf,
  readDocLinks,
  withResendDue,
  readProjects,
  revokeDocLinks,
  signedByUs,
  sendBlockerOf,
  stepOf,
  templateOf,
  termOf,
  toCard,
  toRow,
  writeProject,
} from "./fixtures/projects";
import { companyToday } from "../shared/lib/dates";
import { companyMissingRequisites } from "./fixtures/company";
import { buildMe, readSession } from "./mockSession";
import { markOfName } from "./doNotWorkMarks";

/**
 * Моки EDS · Проекты (D2-5, BFF 0.26.0). Права — как в BFF: чтение — `eds.projects` (менеджер, снабженец, гл. инженер, директор,
 * бухгалтер), действия — `eds.projects` полный (директор и бухгалтер). Переходы статусов договора и акта, сигнатура и размер
 * скана, ошибки и подкоды — как у ERP, чтобы экран и e2e видели настоящее поведение.
 */
type Level = "read" | "full";

function failure(
  status: number,
  code: string,
  message: string,
  source: "bff" | "erp" = "bff",
  details?: Record<string, unknown>,
) {
  return HttpResponse.json({ code, message, source, ...(details ? { details } : {}) }, { status });
}

/** Уполномоченные подписать договор: сотрудник с учётной записью и человек без неё (вне системы) */
const MOCK_HOLDERS = [
  {
    crm_user_id: 41,
    erp_person_id: null,
    full_name: "Демо Директоров",
    position: "Директор",
    signs_off_system: false,
  },
  {
    crm_user_id: null,
    erp_person_id: 4107,
    full_name: "Демо Учредителева",
    position: "Учредитель",
    signs_off_system: true,
  },
];
let signerMode: "one" | "several" | "off_system" = "one";
/** SIGN-DEPUTY-3: the holders the registry answers with, and the viewer barred from signing */
let holders: readonly object[] = MOCK_HOLDERS;
let signerBar: unknown = null;
let registryMode: "ok" | "unavailable" | "not_configured" = "ok";

function guard(need: Level) {
  const session = readSession();
  if (!session) return { error: failure(401, "SESSION_EXPIRED", "Сессия истекла") };
  // Права операций — по объединению ролей, а не по активной роли («вид»), как в BFF.
  const me = buildMe(session);
  const level = me?.resources["eds.projects"];
  if (!level || (need === "full" && level !== "full")) {
    return {
      error: failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff", {
        resource: "eds.projects",
        need,
      }),
    };
  }
  return {
    writer: level === "full",
    // Отметки доставки (L0-1) — право ERP `fulfillment.manage`: раздел «Склад» полный.
    marker: me.resources["erp.stock"] === "full",
    // ДОК-10: решает по отступлению держатель зоны «Право» (раздел `eds.visa.legal`) или администратор
    approver: me.resources["eds.visa.legal"] === "full" || me.resources["admin"] === "full",
    staffId: MOCK_STAFF_ID[session.userId],
  };
}

const notFound = () =>
  failure(404, "NOT_FOUND", "Проект не найден.", "erp", { backend_status: 404 });

const conflict = (reason: string, message: string) =>
  failure(409, "CONFLICT", message, "erp", { backend_status: 409, reason });

function refOf(request: Request): string {
  const path = new URL(request.url).pathname;
  const tail = path.slice(path.indexOf("/eds/projects/") + "/eds/projects/".length);
  return tail.split("/")[0] ?? "";
}

const now = () => new Date().toISOString();

/** Подпись окна «Отправка» договора (как ERP `outbox.window`): человек видел именно это описание. */
const contractWindowToken = (id: number) => `contract-${String(id)}-azamat`;
const actWindowToken = (project: number) => `act-${String(project)}-azamat`;

/** Режим «у клиента нет ни одного получателя»: `localStorage["rt-pf-mock-act-nobody"] = "on"` — только «Только выпустить». */
function actReachesNobody(): boolean {
  try {
    return window.localStorage.getItem("rt-pf-mock-act-nobody") === "on";
  } catch {
    return false;
  }
}

/**
 * Режим «у компании есть утверждённые шаблоны договоров» (ДОК-10): `localStorage["rt-pf-mock-contract-template"] = "on"`
 * до формирования проекта. Без ключа проект собирается прежним путём (переходный режим ERP), и сценарии прежних экранов
 * не меняются.
 */
function templateMode(): boolean {
  try {
    return window.localStorage.getItem("rt-pf-mock-contract-template") === "on";
  } catch {
    return false;
  }
}
const ACTOR = "Демо Бухгалтеров";

function logged(
  p: ProjectState,
  code: string,
  document: "contract" | "act" | "project",
  number: string,
  text: string,
  reason = "",
  onBehalf: ProjectJournalEntry["on_behalf"] = null,
  subject: string | null = null,
): ProjectState {
  return {
    ...p,
    journal: [
      {
        at: now(),
        code,
        text,
        actor_name: ACTOR,
        document,
        number,
        reason,
        on_behalf: onBehalf,
        subject,
      },
      ...p.journal,
    ],
  };
}

// --- договор ------------------------------------------------------------------------------------------------

const TRANSITIONS: Record<
  Exclude<
    ProjectContractActionIn["action"],
    | "sign_ours"
    | "request_deviation"
    | "decide_deviation"
    | "decline_renewal"
    | "restore_renewal"
    | "renew"
    | "send_new_edition"
    | "mark_signed"
    | "remark_vote"
    | "remark_decide"
    | "withdraw"
    | "record_client_decline"
    | "record_client_restore"
  >,
  { from: string[]; to: string; code: string; text: string }
> = {
  send_to_client: {
    from: ["project:unsent"],
    to: "project",
    code: "contract.sent_to_client",
    text: "Проект договора отправлен клиенту на согласование",
  },
  client_agreed: {
    from: ["project:sent"],
    to: "client_agreed",
    code: "contract.client_agreed",
    text: "Редакция договора согласована клиентом",
  },
  reject: {
    from: ["project:sent", "client_agreed", "issued_at_operator"],
    to: "rejected",
    code: "contract.rejected",
    text: "Договор отклонён клиентом",
  },
  revise: {
    from: ["rejected"],
    to: "project",
    code: "contract.revised",
    text: "Проект договора возвращён в работу",
  },
  mark_issued: {
    from: ["client_agreed"],
    to: "issued_at_operator",
    code: "contract.issued_external",
    text: "Договор выставлен в ЭДО",
  },
};

/** Подписан (скан или заметка): ERP закрывает сделку как выигранную и создаёт черновик счёта на предоплату (D2-4 его выставит). */
function signed(
  p: ProjectState,
  ok: { writer: boolean; marker: boolean; approver: boolean },
  code: string,
  text: string,
  note: string,
  hasScan = false,
  signedOn: string | null = null,
): Response {
  const c = p.contract;
  if (!c) return notFound();
  const draft = {
    id: 5000 + p.id,
    number: `СЧ-${String(p.year)}/${String(p.id).padStart(3, "0")}`,
    status: "to_issue" as const,
    total: p.total,
    paid: { amount: "0.00", currency: "UZS" },
    balance_due: p.total,
    issued_at: null,
    due_date: null,
    has_pdf: false,
    sent_to_client: false,
    sent_to_client_on: null,
  };
  const next = logged(
    {
      ...p,
      invoices: p.invoices.length > 0 ? p.invoices : [draft],
      contract: {
        ...c,
        status: "signed",
        signed_at: signedOn ? `${signedOn}T09:00:00+05:00` : now(),
        has_scan: hasScan,
      },
    },
    code,
    "contract",
    c.number,
    text,
    note,
  );
  writeProject(next);
  return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
}

/** Как ERP: принятая редакция клиента из файла в тексте договора не появляется — нужна новая. */
function acceptedEdition(
  c: NonNullable<ProjectState["contract"]>,
  remark: NonNullable<NonNullable<ProjectState["contract"]>["remark"]>,
): NonNullable<ProjectState["contract"]> {
  return {
    ...c,
    status: "client_agreed",
    remark: undefined,
    remark_awaiting: undefined,
    client_agreed_at: now(),
    our_turn: remark.has_file ? "new_edition" : null,
    agreed_remark: remark.has_file
      ? { ...remark, awaiting: [], dispute: false, actions: [] }
      : undefined,
  };
}

/** ДП-1: ответ «Согласен» / «Не согласен» и решение директора; все согласны — редакция контрагента принята. */
function remarkAnswer(
  p: ProjectState,
  body: ProjectContractActionIn,
  ok: { writer: boolean; marker: boolean; approver: boolean },
): Response {
  const c = p.contract;
  const remark = c?.remark;
  if (!c || !remark || c.status !== "project") {
    return conflict("remark_not_open", "Замечаний на согласовании нет.");
  }
  if (body.action === "remark_vote") {
    if (body.approve === false && !body.text?.trim()) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
        fields: ["text"],
      });
    }
    const me = { id: 1, name: "Вы" };
    const votes = [
      ...remark.votes.filter((v) => v.user.id !== me.id),
      { user: me, agree: body.approve === true, comment: (body.text ?? "").trim(), at: now() },
    ];
    const awaiting = (c.remark_awaiting ?? []).filter((person) => person.id !== me.id);
    const accepted = awaiting.length === 0 && votes.every((v) => v.agree);
    const contract: typeof c = accepted
      ? acceptedEdition(c, remark)
      : { ...c, remark: { ...remark, votes }, remark_awaiting: awaiting };
    const next = logged(
      { ...p, contract },
      accepted ? "contract.remark_accepted" : "contract.remark_voted",
      "contract",
      c.number,
      accepted ? "Принята редакция контрагента" : "Ответ по замечаниям контрагента",
      (body.text ?? "").trim(),
    );
    writeProject(next);
    return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
  }
  if (body.approve === false && !body.text?.trim()) {
    return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
      fields: ["text"],
    });
  }
  const accepted = body.approve === true;
  const contract: typeof c = accepted
    ? acceptedEdition(c, remark)
    : { ...c, remark: undefined, remark_awaiting: undefined, our_turn: null };
  const next = logged(
    { ...p, contract },
    accepted ? "contract.remark_accepted" : "contract.remark_countered",
    "contract",
    c.number,
    accepted ? "Принята редакция контрагента" : "Ответ контрагенту: наша редакция",
    (body.text ?? "").trim(),
  );
  writeProject(next);
  return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
}

/** ДС-1: отказ от продления и продление соглашением — по факту подписанного договора. */
function termAction(
  p: ProjectState,
  action: "decline_renewal" | "restore_renewal" | "renew",
): Response {
  const c = p.contract;
  if (!c || termOf(c, true) === null) return conflict("term_not_set", "У договора ещё нет срока.");
  const contract: typeof c =
    action === "decline_renewal"
      ? { ...c, term_declined_by: "company" }
      : action === "restore_renewal"
        ? { ...c, term_declined_by: undefined }
        : {
            ...c,
            term_declined_by: undefined,
            term_until: `${String(Number((c.signed_at ?? "").slice(0, 4)) + 1)}-12-31`,
          };
  const next = logged(
    { ...p, contract },
    action === "decline_renewal"
      ? "contract.renewal_declined"
      : action === "restore_renewal"
        ? "contract.renewal_restored"
        : "contract.term_renewed_by_agreement",
    "contract",
    c.number,
    action === "decline_renewal"
      ? "Отказ от продления договора"
      : action === "restore_renewal"
        ? "Отказ от продления снят"
        : "Договор продлён по соглашению",
    "",
  );
  writeProject(next);
  return HttpResponse.json(toCard(next, true, true, false));
}

/** КЛИЕНТ-ЗАМЕЧАНИЯ: отказ клиента от продления (или возврат) записал сотрудник со слов клиента. */
function clientTermRecord(
  p: ProjectState,
  body: ProjectContractActionIn,
  ok: { writer: boolean; marker: boolean; approver: boolean },
): Response {
  const c = p.contract;
  if (!c || termOf(c, true) === null) return conflict("term_not_set", "У договора ещё нет срока.");
  const decline = body.action === "record_client_decline";
  if (decline && c.term_declined_by) {
    return conflict("term_already_declined", "От продления уже отказались.");
  }
  if (!decline && c.term_declined_by !== "client") {
    return conflict("term_not_declined", "Отказа клиента от продления нет.");
  }
  const contract: typeof c = decline
    ? {
        ...c,
        term_declined_by: "client",
        term_on_behalf: {
          source: body.channel ?? "email",
          person: (body.counterparty_person ?? "").trim(),
          occurred_on: body.occurred_on ?? null,
          recorded_by: ACTOR,
        },
      }
    : { ...c, term_declined_by: undefined };
  if (!decline) delete contract.term_on_behalf;
  const next = logged(
    { ...p, contract },
    decline ? "contract.renewal_declined" : "contract.renewal_restored",
    "contract",
    c.number,
    decline
      ? "Сотрудник записал отказ клиента от продления"
      : "Сотрудник записал: клиент вернул продление",
    "",
    {
      channel: body.channel ?? "email",
      counterparty_person: (body.counterparty_person ?? "").trim(),
    },
  );
  writeProject(next);
  return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
}

/** КЛИЕНТ-ЗАМЕЧАНИЯ: замечания клиента без Кабинета записал сотрудник; своя редакция — файлом (`remarks-file`). */
function clientRemarkRecord(
  p: ProjectState,
  input: {
    channel?: string;
    counterparty_person?: string;
    occurred_on?: string;
    comment?: string;
    file?: string;
  },
  ok: { writer: boolean; marker: boolean; approver: boolean },
): Response {
  const c = p.contract;
  const fields = [
    !input.channel ? "channel" : null,
    !input.counterparty_person?.trim() ? "counterparty_person" : null,
    !input.occurred_on ? "occurred_on" : null,
    !input.comment?.trim() ? "comment" : null,
  ].filter((name): name is string => name !== null);
  if (fields.length > 0) {
    return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", { fields });
  }
  if (!c || c.status !== "project" || !c.sent_to_client) {
    return conflict("contract_remark_not_allowed", "Договор не у клиента.");
  }
  if (c.remark) return conflict("remark_open", "Прежние замечания клиента ещё на согласовании.");
  const person = (input.counterparty_person ?? "").trim();
  const channel = (input.channel ?? "email") as ClientOnBehalfSource["source"];
  const contract: typeof c = {
    ...c,
    our_turn: "answer_remarks",
    remark: {
      id: 2,
      edition: 1,
      received_at: now(),
      author_name: person,
      comment: (input.comment ?? "").trim(),
      file_name: input.file ?? "",
      has_file: Boolean(input.file),
      summary: { changed: [], added: [], removed: [], total: 0, comparable: false },
      items: [],
      votes: [],
      deciders: [],
    },
    remark_awaiting: [],
    remark_on_behalf: {
      source: channel,
      person,
      occurred_on: input.occurred_on ?? null,
      recorded_by: ACTOR,
    },
  };
  const next = logged(
    { ...p, contract },
    "contract.remark_recorded_by_staff",
    "contract",
    c.number,
    "Сотрудник записал замечания клиента",
    "",
    { channel, counterparty_person: person },
  );
  writeProject(next);
  return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
}

/** Наша подпись, заявка на отступление и решение «Право»; после подписи без помех договор уходит в Кабинет сам. */
function templateAction(
  p: ProjectState,
  body: ProjectContractActionIn,
  ok: { writer: boolean; marker: boolean; approver: boolean },
): Response {
  const c = p.contract;
  const tpl = c?.template;
  if (!c || !tpl) return conflict("contract_not_from_template", "Договор собран не по шаблону.");
  if (c.sent_to_client) return conflict("contract_already_sent", "Договор уже ушёл клиенту.");
  const decided = body.approve === true ? "approved" : "rejected";
  let step: { template: typeof tpl; code: string; label: string };
  if (body.action === "sign_ours") {
    const named = body.signer_crm_user_id ?? body.signer_person_id;
    if (named === undefined || named === null) {
      return failure(
        400,
        "SIGNER_REQUIRED",
        "Назовите подписанта из списка уполномоченных.",
        "erp",
      );
    }
    if (tpl.signed_ours_at) {
      return conflict("contract_already_signed_by_us", "Договор уже подписан от компании.");
    }
    step = {
      template: { ...tpl, signed_ours_at: now() },
      code: "contract.signed_by_us",
      label: "Договор подписан от компании до отправки",
    };
  } else if (body.action === "request_deviation") {
    if (!body.text?.trim()) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
        fields: ["text"],
      });
    }
    step = {
      template: { ...tpl, deviation: "requested", deviation_text: body.text.trim() },
      code: "contract.deviation_requested",
      label: "Запрошено отступление от шаблона договора",
    };
  } else {
    if (!ok.approver) {
      return failure(403, "FORBIDDEN", "Действие не положено вашей роли.", "erp", {
        backend_status: 403,
      });
    }
    step = {
      template: { ...tpl, deviation: decided },
      code: `contract.deviation_${decided}`,
      label: `Отступление от шаблона ${decided === "approved" ? "одобрено" : "отклонено"}`,
    };
  }
  let contract: typeof c = { ...c, template: step.template };
  // Авто-отправка: отступления нет (виз нет) и ничто не мешает.
  const free = templateOf(contract, true, ok.approver);
  if (free && !free.visas_required && sendBlockerOf(contract) === null) {
    contract = { ...contract, sent_to_client: true };
  }
  const next = logged(
    { ...p, contract },
    step.code,
    "contract",
    c.number,
    step.label,
    step.template.deviation_text,
  );
  writeProject(next);
  return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
}

function stateOf(p: ProjectState): string {
  const c = p.contract;
  if (!c) return "";
  return c.status === "project" ? (c.sent_to_client ? "project:sent" : "project:unsent") : c.status;
}

/** Сигнатура скана: PDF, JPG, PNG, WEBP (как проверяет ERP); пустой файл и чужой тип — `scan_invalid`. */
async function scanVerdict(request: Request): Promise<"ok" | "invalid" | "missing" | "large"> {
  // Файл из multipart без `request.formData()`: в jsdom (vitest) разбор форм в Node не знает чужой `File`,
  // а мок работает и там, и в браузере. Тело читается как latin1: байты и смещения совпадают.
  const boundary = /boundary=([^;]+)/.exec(request.headers.get("content-type") ?? "")?.[1];
  if (!boundary) return "missing";
  const raw = new Uint8Array(await request.arrayBuffer());
  if (raw.length > 20 * 1024 * 1024 + 1024) return "large";
  const text = Array.from(raw, (byte) => String.fromCharCode(byte)).join("");
  for (const part of text.split(`--${boundary}`)) {
    const split = part.indexOf("\r\n\r\n");
    if (split < 0) continue;
    const head = part.slice(0, split);
    const name = /filename="([^"]*)"/.exec(head)?.[1];
    if (name === undefined || !/name="file"/.test(head)) continue;
    const body = part.slice(split + 4).replace(/\r\n$/, "");
    if (body.length > 20 * 1024 * 1024) return "large";
    if (body.length === 0) return "invalid";
    const lower = name.toLowerCase();
    const pdf = body.startsWith("%PDF") && lower.endsWith(".pdf");
    const png = body.startsWith("\x89PNG") && lower.endsWith(".png");
    const jpg = body.startsWith("\xff\xd8\xff") && /\.jpe?g$/.test(lower);
    const webp = body.startsWith("RIFF") && body.slice(8, 12) === "WEBP" && lower.endsWith(".webp");
    return pdf || png || jpg || webp ? "ok" : "invalid";
  }
  return "missing";
}

function scanFailure(verdict: "invalid" | "missing" | "large") {
  if (verdict === "large") {
    return failure(413, "PAYLOAD_TOO_LARGE", "Скан больше 20 МБ.", "bff", {
      max_bytes: 20 * 1024 * 1024,
    });
  }
  const reason = verdict === "missing" ? "scan_required" : "scan_invalid";
  return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "erp", {
    backend_status: 400,
    backend_code: reason.toUpperCase(),
    reason,
    fields: ["file"],
  });
}

/** Текстовые поля и имя файла формы multipart (без `request.formData()` — см. `scanVerdict`). */
async function multipartFields(
  request: Request,
): Promise<Record<string, string> & { fileName?: string }> {
  const boundary = /boundary=([^;]+)/.exec(request.headers.get("content-type") ?? "")?.[1];
  const out: Record<string, string> & { fileName?: string } = {};
  if (!boundary) return out;
  const raw = new Uint8Array(await request.arrayBuffer());
  const text = new TextDecoder().decode(raw);
  for (const part of text.split(`--${boundary}`)) {
    const split = part.indexOf("\r\n\r\n");
    if (split < 0) continue;
    const head = part.slice(0, split);
    const name = /name="([^"]*)"/.exec(head)?.[1];
    if (!name) continue;
    const file = /filename="([^"]*)"/.exec(head)?.[1];
    if (file !== undefined) {
      if (file) out.fileName = file;
      continue;
    }
    out[name] = part.slice(split + 4).replace(/\r\n$/, "");
  }
  return out;
}

const BLANK_RECORD: ProjectDeliveryLineRecord = {
  kind: "",
  recorded_by_name: "",
  channel: "phone",
  counterparty_person: "",
  occurred_on: null,
  evidence_name: "",
  claim: "",
  claimed_at: null,
  resolution: "",
  resolution_note: "",
  settled_by_name: "",
};

function fieldFailure(reason: string, field: string, message: string) {
  return failure(422, "VALIDATION_FAILED", message, "erp", {
    backend_status: 400,
    backend_code: reason.toUpperCase(),
    reason,
    fields: [field],
  });
}

// --- обработчики --------------------------------------------------------------------------------------------

const STEP_ORDER = ["CONTRACT", "PAYMENT", "DONE"];
/** Порядок «щелчком по шапке» (Х-15), как у ERP: белый список полей, `-` — по убыванию, пустые — в конце. */
const SORT_FIELDS: Record<string, (row: ProjectRow) => string | number | null> = {
  number: (row) => row.number,
  client: (row) => row.client_name,
  step: (row) => STEP_ORDER.indexOf(row.step),
  due_date: (row) => row.due_date,
  responsible: (row) => row.responsible?.name ?? null,
};

function sortedBy(rows: ProjectRow[], sort: string | null): ProjectRow[] {
  const desc = sort?.startsWith("-") ?? false;
  const value = SORT_FIELDS[desc ? (sort ?? "").slice(1) : (sort ?? "")];
  if (!value) return rows;
  const filled = rows.filter((row) => value(row) !== null && value(row) !== "");
  const empty = rows.filter((row) => value(row) === null || value(row) === "");
  filled.sort((a, b) => {
    const x = value(a);
    const y = value(b);
    const result =
      typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
    return desc ? -result : result;
  });
  return [...filled, ...empty];
}

/** Подпись окна «Отправка» договора: после отправки прежняя не проходит (ERP: версия документа в подписи). */
function windowTokenOf(c: { id: number; sent_to_client: boolean }): string {
  return `${contractWindowToken(c.id)}${c.sent_to_client ? "-resend" : ""}`;
}

/** Число списка «Проекты · Мои» (`mine=true`) — то, что считает пункт меню «Проекты». */
export function myProjectsCount(): number {
  const session = readSession();
  if (!session) return 0;
  const staffId = MOCK_STAFF_ID[session.userId];
  return readProjects().filter((p) => p.manager.id === staffId).length;
}

export const edsProjectsHandlers = [
  http.get("*/eds/projects", ({ request }) => {
    const ok = guard("read");
    if (ok.error) return ok.error;
    const url = new URL(request.url);
    const mine = url.searchParams.get("mine") === "true";
    const problems = url.searchParams.get("problems") === "true";
    const step = url.searchParams.get("step") as ProjectStage | null;
    const q = (url.searchParams.get("q") ?? "").trim().toLowerCase();
    const limit = Number(url.searchParams.get("limit") ?? 25);
    const offset = Number(url.searchParams.get("offset") ?? 0);
    const found = [...readProjects()]
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
      .filter((p) => !mine || p.manager.id === ok.staffId)
      .filter((p) => !problems || problemsOf(p).length > 0)
      .filter((p) => !step || stepOf(p) === step)
      .filter(
        (p) =>
          !q ||
          [p.title, p.client, p.contract?.number, p.quote.number, numberOf(p)]
            .filter(Boolean)
            .some((v) => String(v).toLowerCase().includes(q)),
      );
    const rows = sortedBy(found.map(toRow), url.searchParams.get("sort"));
    const page: ProjectPage = {
      items: rows.slice(offset, offset + limit),
      total: found.length,
      offset,
      limit,
    };
    return HttpResponse.json(page);
  }),

  http.get("*/eds/projects/:ref", ({ request }) => {
    const ok = guard("read");
    if (ok.error) return ok.error;
    const project = findProject(refOf(request));
    return project
      ? HttpResponse.json({
          ...toCard(project, ok.writer, ok.marker, ok.approver),
          do_not_work: markOfName(project.client),
          ...(signerBar ? { signer_bar: signerBar } : {}),
        })
      : notFound();
  }),

  http.post("*/eds/projects/:ref/contract/draft", ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    if (p.contract) return conflict("contract_exists", "Проект договора уже сформирован.");
    const number = `ДОГ-${String(p.year)}/${String(p.id).padStart(3, "0")}`;
    const next = logged(
      {
        ...p,
        contract: {
          id: 900 + p.id,
          number,
          status: "project",
          sent_to_client: false,
          total: p.total,
          created_at: now(),
          client_agreed_at: null,
          signed_at: null,
          has_scan: false,
          visas: "none",
          // ДОК-10: проект собирается из утверждённого шаблона вида контрагента (шаблон по умолчанию из настроек)
          ...(templateMode()
            ? {
                template: {
                  id: 1,
                  name: "Договор с клиентом · поставка",
                  edition: 3,
                  deviation: "none" as const,
                  deviation_text: "",
                  signed_ours_at: null,
                },
              }
            : {}),
        },
      },
      "contract.created",
      "contract",
      number,
      "Создан проект договора",
    );
    writeProject(next);
    return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver), { status: 201 });
  }),

  http.get("*/eds/projects/:ref/contract/send-window", ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    if (!p.contract) return conflict("document_changed", "Договор изменился.");
    // Окно — у неотправленного и у ждущего согласования клиента (повтор, как ERP)
    if (p.contract.sent_to_client && p.contract.status !== "project") {
      return conflict("send_not_available", "Договор уже отправлен.");
    }
    const window: OutboxWindow = {
      kind: "contract",
      number: p.contract.number,
      title: `Договор № ${p.contract.number} на подпись`,
      recipients: [
        {
          name: "Азамат Тестов",
          address: "azamat@client.example",
          channels: ["email", "cabinet"],
          document_letter: true,
        },
      ],
      channels: ["email", "cabinet"],
      reaches_nobody: false,
      company_id: 1003,
      unreachable: [],
      from_name: "Демо Менеджеров",
      signature_executor_id: 41,
      reply_to: ["manager@demo.example"],
      reply_to_company_mailbox: true,
      language: "ru",
      attachment_pdf: true,
      token: windowTokenOf(p.contract),
    };
    return HttpResponse.json(window);
  }),

  http.post("*/eds/projects/:ref/contract", async ({ request }) => {
    // Решение по отступлению принимает держатель «Право» (раздел `eds.visa.legal`); «Проекты» у него — чтение (как BFF).
    const ok = guard("read");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    if (!p.contract) return conflict("document_changed", "Договор изменился.");
    const body = (await request.json()) as ProjectContractActionIn;
    // ДП-1: ответ на замечания даёт и сотрудник с «Проекты» — чтение (кто вправе, решает ERP)
    const answers = body.action === "remark_vote" || body.action === "remark_decide";
    if (!ok.writer && !(body.action === "decide_deviation" && ok.approver) && !answers) {
      return failure(403, "FORBIDDEN", "Раздел или действие не положены вашей роли.", "bff", {
        resource: "eds.projects",
        need: "full",
      });
    }
    if (body.action === "reject" && !body.reason?.trim()) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
        fields: ["reason"],
      });
    }
    // A2: «Согласован клиентом» — канал и лицо со стороны клиента обязательны (BFF отклоняет до ERP).
    if (body.action === "client_agreed" && (!body.channel || !body.counterparty_person?.trim())) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
        fields: [body.channel ? "counterparty_person" : "channel"],
      });
    }
    if (body.action === "withdraw") {
      // DOC-CANCEL: причина обязательна (422 в BFF), подписанный договор не отменяется; отменённый из карточки уходит
      if (!body.reason?.trim()) {
        return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
          fields: ["reason"],
        });
      }
      if (p.contract.status === "signed") {
        return conflict("contract_transition_not_allowed", "Договор сейчас в другом статусе.");
      }
      const number = p.contract.number;
      const next = logged(
        { ...p, contract: null },
        "contract.cancelled",
        "contract",
        number,
        "Договор отменён",
        body.reason.trim(),
      );
      writeProject(next);
      return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
    }
    if (
      body.action === "sign_ours" ||
      body.action === "request_deviation" ||
      body.action === "decide_deviation"
    ) {
      return templateAction(p, body, ok);
    }
    if (body.action === "mark_signed") {
      if (!body.note?.trim()) {
        return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
          fields: ["note"],
        });
      }
      if (stateOf(p) !== "client_agreed" && stateOf(p) !== "issued_at_operator") {
        return conflict("contract_transition_not_allowed", "Договор сейчас в другом статусе.");
      }
      return signed(
        p,
        ok,
        "contract.marked_signed",
        "Договор отмечен подписанным",
        body.note.trim(),
      );
    }
    if (body.action === "remark_vote" || body.action === "remark_decide") {
      return remarkAnswer(p, body, ok);
    }
    if (body.action === "record_client_decline" || body.action === "record_client_restore") {
      if (!body.channel || !body.counterparty_person?.trim() || !body.occurred_on) {
        return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
          fields: [
            !body.channel ? "channel" : !body.occurred_on ? "occurred_on" : "counterparty_person",
          ],
        });
      }
      return clientTermRecord(p, body, ok);
    }
    if (
      body.action === "decline_renewal" ||
      body.action === "restore_renewal" ||
      body.action === "renew"
    ) {
      return termAction(p, body.action);
    }
    if (body.action === "send_new_edition") {
      return conflict("term_no_new_edition", "Новой утверждённой редакции шаблона нет.");
    }
    // OUTBOX: клиенту договор уходит только из окна «Отправка» — с её подписью
    if (body.action === "send_to_client" && body.send_token !== windowTokenOf(p.contract)) {
      return conflict(
        "send_window_stale",
        "Получатели или каналы изменились: откройте окно «Отправка» заново.",
      );
    }
    // OUT-D: повтор отправки — только сообщение клиенту, статус и файл те же
    if (body.action === "send_to_client" && stateOf(p) === "project:sent") {
      return HttpResponse.json(toCard(p, ok.writer, ok.marker, ok.approver));
    }
    const rule = TRANSITIONS[body.action];
    // Одна проверка ERP (`contract_flow.send_blocker`): правила шаблона (ДОК-10) отвечают своим кодом, визы (Х-1) — 409
    // `CONTRACT_VISAS_REQUIRED`.
    const blocker = body.action === "send_to_client" ? sendBlockerOf(p.contract) : null;
    if (blocker) {
      return blocker.code.startsWith("CONTRACT_")
        ? conflict(blocker.code.toLowerCase(), blocker.message)
        : conflict(
            "contract_visas_required",
            "Договор нельзя отправить клиенту: сначала нужны визы.",
          );
    }
    const newEdition = body.action === "revise" && Boolean(p.contract.agreed_remark);
    if (!newEdition && !rule.from.includes(stateOf(p))) {
      return conflict("contract_transition_not_allowed", "Договор сейчас в другом статусе.");
    }
    const c = p.contract;
    const sent = body.action === "send_to_client" || (body.action !== "revise" && c.sent_to_client);
    const next = logged(
      {
        ...p,
        contract: {
          ...c,
          status: rule.to as typeof c.status,
          sent_to_client: sent,
          ...(body.action === "revise" ? { our_turn: null, agreed_remark: undefined } : {}),
          client_agreed_at:
            body.action === "client_agreed"
              ? now()
              : body.action === "revise"
                ? null
                : c.client_agreed_at,
        },
      },
      rule.code,
      "contract",
      c.number,
      rule.text,
      (body.reason ?? body.note ?? "").trim(),
      body.action === "client_agreed" && body.channel
        ? { channel: body.channel, counterparty_person: (body.counterparty_person ?? "").trim() }
        : null,
    );
    writeProject(next);
    return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
  }),

  // OBL-1b: кто вправе подписать (реестр полномочий): с учётной записью и человек без неё
  http.get("*/eds/projects/:ref/contract/signers", () => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    if (registryMode !== "ok") {
      return failure(503, "BACKEND_UNAVAILABLE", "Сервис временно недоступен.", "erp", {
        reason:
          registryMode === "unavailable" ? "signing_registry" : "signing_registry_not_configured",
      });
    }
    return HttpResponse.json({ items: holders });
  }),

  // Только мок: реестр полномочий отвечает (`ok`), временно молчит (`unavailable`) или не подключён (`not_configured`)
  http.post("*/eds/projects/:ref/mock/registry", async ({ request }) => {
    registryMode = ((await request.json()) as { mode: typeof registryMode }).mode;
    return HttpResponse.json({ ok: true });
  }),

  // Только мок: сколько держателей полномочия у реестра (`several` — двое, `off_system` — один без учётной записи)
  http.post("*/eds/projects/:ref/mock/signer-mode", async ({ request }) => {
    const set = (await request.json()) as {
      mode: typeof signerMode;
      holders?: object[];
      bar?: unknown;
    };
    signerMode = set.mode;
    holders = set.holders ?? MOCK_HOLDERS;
    signerBar = set.bar ?? null;
    return HttpResponse.json({ ok: true });
  }),

  // OBL-1: подписанный на бумаге оригинал: подписант из реестра, скан, дата; нажавший — «кто внёс»
  http.post("*/eds/projects/:ref/contract/original", async ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p?.contract) return notFound();
    const fields = await multipartFields(request.clone());
    const who = MOCK_HOLDERS.find((h) =>
      fields["signer_person_id"]
        ? String(h.erp_person_id) === fields["signer_person_id"]
        : String(h.crm_user_id) === fields["signer_crm_user_id"],
    );
    // наша подпись уже стоит: вносится только скан клиента, подписанта не спрашиваем (как ERP `record_original`)
    const ours = signedByUs(p.contract);
    if (!ours && !who)
      return conflict("signer_not_authorized", "У этого человека нет права подписать.");
    const next = {
      ...p,
      contract: {
        ...p.contract,
        paper: {
          signer_name: ours ? MOCK_SIGNER : (who?.full_name ?? ""),
          signer_position: ours ? "" : (who?.position ?? ""),
          signer_without_account: ours ? false : (who?.signs_off_system ?? false),
          signed_on: fields["signed_on"] ?? null,
          recorded_by: "Демо Бухгалтерова",
          recorded_at: now(),
          visas_skipped: p.contract.visas === undefined ? false : p.contract.visas !== "signed",
        },
      },
    };
    writeProject(next);
    return signed(
      next,
      ok,
      "contract.original_recorded",
      "Внесён подписанный оригинал договора",
      "",
      true,
      fields["signed_on"] ?? null,
    );
  }),

  // «На подпись» (SIGN-4): у договора открывает круг виз бухгалтера и юриста; сколько виз собрано, решают они в EDS.
  http.post("*/eds/projects/:ref/signing", async ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    const body = (await request.json()) as { kind: string; signer_crm_user_id?: number };
    const named = body.signer_crm_user_id;
    if (named !== undefined && !(Number.isInteger(named) && named >= 1 && named <= 2147483647)) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
        fields: ["signer_crm_user_id"],
      });
    }
    const c = p.contract;
    if (body.kind === "contract" && signerMode !== "one" && body.signer_crm_user_id === undefined) {
      const several = signerMode === "several";
      return failure(409, "CONFLICT", "Подписать вправе несколько человек.", "erp", {
        reason: several ? "signer_choice_required" : "signing_off_system",
        signers: several ? holders : MOCK_HOLDERS.filter((h) => h.signs_off_system),
      });
    }
    const next =
      body.kind === "contract" && c && (c.visas === "none" || (c.template && c.visas === undefined))
        ? { ...p, contract: { ...c, visas: "pending" as const } }
        : p;
    writeProject(next);
    return HttpResponse.json(toCard(next, ok.writer, ok.marker));
  }),

  // Только мок: ход дел в EDS без участия экрана — визы поставлены (`collected`) или подписал уполномоченный (`signed`).
  http.post("*/eds/projects/:ref/mock/signing-step", async ({ request }) => {
    const p = findProject(refOf(request));
    if (!p?.contract) return notFound();
    const body = (await request.json()) as {
      visas: "pending" | "collected" | "signed";
      awaiting?: ProjectAwaiting;
      deputy_visas?: ProjectDeputyVisa[];
      /** SIGN-DEPUTY-3: what the row of the step says besides the route */
      row?: { held_by?: string; visa_bars_signature?: boolean };
      /** Latin number for the demo PDF (its font draws no Cyrillic) */
      number?: string;
    };
    const awaiting = body.awaiting ? { mock_awaiting: body.awaiting } : {};
    const deputies = body.deputy_visas ? { mock_deputy_visas: body.deputy_visas } : {};
    const number = body.number ?? p.contract.number;
    writeProject({
      ...p,
      contract: { ...p.contract, number, visas: body.visas, ...awaiting, ...deputies },
    });
    const approval = body.awaiting?.signing_approval_id;
    if (approval) {
      const visa = body.awaiting?.signing_step === "visa";
      addMockSigningStep({
        id: approval,
        kind: "contract",
        action: visa ? "visa" : "sign",
        step: visa ? "Виза: финансы" : "Подписать",
        number,
        title: `Договор поставки · ${p.client}`,
        amount: p.contract.total.amount,
        currency: p.contract.total.currency,
        created_at: p.contract.created_at,
        ...(body.awaiting?.block ? { block: body.awaiting.block } : {}),
        ...(body.awaiting?.signature_bar ? { signature_bar: body.awaiting.signature_bar } : {}),
        ...body.row,
        deal_number: `ПР-${String(p.year)}-${String(p.id)}`,
        lines: [
          `Contract No. ${number} dated 20.11.2026`,
          "Demo Trade LLC",
          `Total ${p.contract.total.amount} UZS`,
        ],
      });
    }
    return HttpResponse.json({ ok: true });
  }),

  // КЛИЕНТ-ЗАМЕЧАНИЯ: замечания клиента к договору со слов — словами или со своей редакцией (DOCX, XLSX)
  http.post("*/eds/projects/:ref/contract/remarks", async ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p?.contract) return notFound();
    return clientRemarkRecord(p, (await request.json()) as Record<string, string>, ok);
  }),
  http.post("*/eds/projects/:ref/contract/remarks-file", async ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p?.contract) return notFound();
    const fields = await multipartFields(request.clone());
    return clientRemarkRecord(
      p,
      {
        channel: fields["channel"] ?? "",
        counterparty_person: fields["counterparty_person"] ?? "",
        occurred_on: fields["occurred_on"] ?? "",
        comment: fields["comment"] ?? "",
        file: fields.fileName ?? "",
      },
      ok,
    );
  }),

  http.post("*/eds/projects/:ref/contract/scan", async ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p?.contract) return notFound();
    if (stateOf(p) !== "client_agreed" && stateOf(p) !== "issued_at_operator") {
      return conflict("contract_transition_not_allowed", "Договор сейчас в другом статусе.");
    }
    const verdict = await scanVerdict(request.clone());
    if (verdict !== "ok") return scanFailure(verdict);
    return signed(
      p,
      ok,
      "contract.scan_attached",
      "Прикреплён скан подписанного договора",
      "",
      true,
    );
  }),

  // --- акт --------------------------------------------------------------------------------------------------

  http.get("*/eds/projects/:ref/act/send-window", ({ request }) => {
    // WAY-BILL-1: права отправлять акт нет — отказ ERP с «кто может»
    if (localStorage.getItem("rt-pf-mock-act-window-forbidden") === "on") {
      return HttpResponse.json(
        {
          code: "FORBIDDEN",
          message: "Действие не положено вашей роли.",
          source: "erp",
          details: { reason: "role_not_permitted" },
          who_can: [{ name: "Дарья Директорова" }, { name: "Борис Счётов" }],
        },
        { status: 403 },
      );
    }
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    const a = p.act;
    if (a && a.status !== "issued" && a.status !== "returned") {
      return conflict("send_not_available", "Отправить можно только выставленный акт.");
    }
    const nobody = actReachesNobody();
    // контакт только с Telegram: письма нет, вложения нет, ссылку шлёт бот
    const botOnly = localStorage.getItem("rt-pf-mock-act-telegram") === "on";
    const number = a?.number ?? "";
    const person: OutboxWindow["recipients"][number] = botOnly
      ? { name: "Азамат Тестов", address: "", channels: ["telegram"], document_letter: false }
      : {
          name: "Азамат Тестов",
          address: "azamat@client.example",
          channels: ["email", "cabinet"],
          document_letter: true,
        };
    const window: OutboxWindow = {
      kind: "act",
      number,
      title: `Акт${number ? ` № ${number}` : ""} ждёт вашего ответа`,
      recipients: nobody ? [] : [person],
      channels: nobody ? [] : person.channels,
      reaches_nobody: nobody,
      company_id: 1003,
      unreachable: nobody
        ? [{ name: "Мадина Тестова", address: "" }]
        : localStorage.getItem("rt-pf-mock-act-skipped")
          ? [{ name: "Мадина Тестова", address: "madina@client.example" }]
          : [],
      request_number: localStorage.getItem("rt-pf-mock-act-skipped") ? "ЗВ-2026-120" : null,
      last_sent_on: a?.status === "issued" ? (a.sent_to_client_on ?? null) : null,
      from_name: "Демо Менеджеров",
      signature_executor_id: 41,
      reply_to: ["manager@demo.example"],
      reply_to_company_mailbox: true,
      language: "ru",
      attachment_pdf: !nobody && !botOnly,
      token: actWindowToken(p.id),
    };
    return HttpResponse.json(window);
  }),

  http.post("*/eds/projects/:ref/act", async ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    const body = (await request.json()) as ProjectActActionIn;
    if ((body.action === "return" || body.action === "cancel") && !body.reason?.trim()) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
        fields: ["reason"],
      });
    }
    // OUTBOX: без подписи окна «Отправка» клиенту ничего не уходит (как ERP)
    const token = body.send_token ?? null;
    const needsWindow = ["issue", "reissue", "send"].includes(body.action) && !actReachesNobody();
    if (needsWindow && token !== actWindowToken(p.id)) {
      return conflict(
        token === null ? "send_confirmation_required" : "send_window_stale",
        "Отправка подтверждается в окне «Отправка».",
      );
    }
    const sentOn = token === null ? null : now().slice(0, 10);
    if (body.action === "issue") {
      if (p.act) return conflict("act_already_exists", "Акт по этому проекту уже есть.");
      if (!p.invoices.some((i) => ["issued", "partial", "paid", "overdue"].includes(i.status))) {
        return conflict(
          "no_invoice",
          "Акт можно выпустить по выставленному счёту: счёта пока нет.",
        );
      }
      if (!actDelivered(p)) {
        return conflict("not_delivered", "Акт выпускается после доставки: товар ещё не доставлен.");
      }
      const number = `АКТ-${String(p.year)}/${String(p.id).padStart(3, "0")}`;
      const next = logged(
        {
          ...p,
          act: {
            id: 800 + p.id,
            number,
            status: "issued",
            total: p.total,
            issued_at: now().slice(0, 10),
            signed_at: null,
            rejection_reason: "",
            has_scan: false,
            sent_to_client_on: sentOn,
          },
        },
        "act.issued",
        "act",
        number,
        "Акт выпущен",
      );
      writeProject(next);
      return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
    }
    const a = p.act;
    if (!a) return notFound();
    if (body.action === "cancel") {
      // DOC-CANCEL: аннулировать можно проект и выпущенный акт; подписанный — нет
      if (a.status !== "issued" && a.status !== "returned") {
        return conflict("act_cancel_not_allowed", "Акт уже согласован или аннулирован.");
      }
      const reason = (body.reason ?? "").trim();
      const next = logged(
        {
          ...p,
          act: null,
          cancelled: [
            ...(p.cancelled ?? []),
            { kind: "act", id: a.id, number: a.number, total: a.total, at: now(), reason },
          ],
        },
        "act.cancelled",
        "act",
        a.number,
        "Акт аннулирован",
        reason,
      );
      writeProject(next);
      return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
    }
    if (body.action === "return") {
      if (a.status !== "issued")
        return conflict("act_sign_not_allowed", "Акт сейчас в другом статусе.");
      const reason = (body.reason ?? "").trim();
      const next = logged(
        { ...p, act: { ...a, status: "returned", rejection_reason: reason } },
        "act.rejected",
        "act",
        a.number,
        "Акт возвращён заказчиком",
        reason,
      );
      writeProject(next);
      return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
    }
    if (body.action === "send") {
      if (a.status !== "issued") return conflict("send_not_available", "Отправить нечего.");
      const delivered = { ...p, act: { ...a, sent_to_client_on: a.sent_to_client_on ?? sentOn } };
      writeProject(delivered);
      return HttpResponse.json(toCard(delivered, ok.writer, ok.marker, ok.approver));
    }
    if (a.status !== "returned")
      return conflict("act_sign_not_allowed", "Акт сейчас в другом статусе.");
    const next = logged(
      { ...p, act: { ...a, status: "issued", sent_to_client_on: sentOn } },
      "act.issued",
      "act",
      a.number,
      "Акт выпущен заново",
    );
    writeProject(next);
    return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
  }),

  http.post("*/eds/projects/:ref/act/scan", async ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p?.act) return notFound();
    if (p.act.status !== "issued") {
      return conflict("act_sign_not_allowed", "Акт сейчас в другом статусе.");
    }
    const verdict = await scanVerdict(request.clone());
    if (verdict !== "ok") return scanFailure(verdict);
    const moment = now();
    let next = logged(
      { ...p, act: { ...p.act, status: "signed", signed_at: moment, has_scan: true } },
      "act.scan_attached",
      "act",
      p.act.number,
      "Прикреплён скан подписанного акта",
    );
    // Акт подписан и все счета оплачены — проект «Выполнено» (одна запись в журнале).
    if (isDone(next)) {
      next = logged(next, "project.done", "project", "", "Проект выполнен");
    }
    writeProject(next);
    return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
  }),

  // --- счёт (DOC-CANCEL) --------------------------------------------------------------------------------------

  http.post("*/eds/projects/:ref/invoices/:invoiceId/cancel", async ({ request, params }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    const body = (await request.json()) as { reason?: string };
    // Причина обязательна (422 в BFF)
    if (!body.reason?.trim()) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
        fields: ["reason"],
      });
    }
    const id = Number(params.invoiceId);
    const invoice = p.invoices.find((i) => i.id === id);
    if (!invoice) return notFound();
    if (invoice.status === "paid" || invoice.status === "partial") {
      return failure(
        422,
        "VALIDATION_FAILED",
        "По счёту есть оплата: отменить его нельзя.",
        "erp",
        { reason: "invoice_cannot_cancel_paid" },
      );
    }
    const reason = body.reason.trim();
    // Отменённый счёт остаётся в проекте строкой «Отменён» с причиной
    const next = {
      ...p,
      invoices: p.invoices.filter((i) => i.id !== id),
      cancelled: [
        ...(p.cancelled ?? []),
        {
          kind: "invoice" as const,
          id,
          number: invoice.number,
          total: invoice.total,
          at: now(),
          reason,
        },
      ],
    };
    writeProject(next);
    return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
  }),

  // «Выставить счёт» вручную: сумма без НДС и назначение; НДС 12 % и номер ставит ERP (в моке — по порядку)
  http.post("*/eds/projects/:ref/invoices", async ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    const body = (await request.json()) as { amount?: string; purpose?: string; due_days?: number };
    const amount = Number(body.amount);
    if (!Number.isFinite(amount) || amount <= 0 || !body.purpose?.trim()) {
      return failure(422, "VALIDATION_FAILED", "Проверьте заполнение полей.", "bff", {
        fields: ["amount"],
      });
    }
    // Реквизитов компании нет — ERP не выставляет счёт и называет, чего не хватает (LIST 8)
    const missing = companyMissingRequisites();
    if (missing.length > 0) {
      return failure(
        422,
        "VALIDATION_FAILED",
        "Счёт не выставлен: заполните реквизиты, ИНН и адрес своей компании.",
        "erp",
        {
          backend_status: 400,
          backend_code: "SELLER_BANK_DETAILS_REQUIRED",
          reason: "seller_bank_details_required",
          missing,
        },
      );
    }
    const all = [...p.invoices.map((i) => i.id), ...(p.cancelled ?? []).map((c) => c.id)];
    const id = Math.max(4500, ...all) + 1;
    const total = (amount * 1.12).toFixed(2);
    const created: ProjectInvoice = {
      id,
      number: `СЧ-2026/${String(id - 4300)}`,
      status: "issued",
      total: { amount: total, currency: "UZS" },
      paid: { amount: "0.00", currency: "UZS" },
      balance_due: { amount: total, currency: "UZS" },
      issued_at: now().slice(0, 10),
      due_date: new Date(Date.now() + (body.due_days ?? 10) * 86400000).toISOString().slice(0, 10),
      has_pdf: true,
      sent_to_client: false,
      sent_to_client_on: null,
      actions: [],
    };
    const next = { ...p, invoices: [...p.invoices, created] };
    writeProject(next);
    return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
  }),

  // --- поставка и акт за клиента (КЛИЕНТ-ЗА-2) ---------------------------------------------------------------

  http.post("*/eds/projects/:ref/delivery/client", async ({ request }) => {
    const ok = guard("read");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    if (!ok.marker) {
      return failure(403, "FORBIDDEN", "Действие не положено вашей роли.", "erp", {
        backend_status: 403,
        backend_code: "ROLE_NOT_PERMITTED",
        reason: "role_not_permitted",
      });
    }
    const form = await multipartFields(request.clone());
    const nos = (form.line_nos ?? "")
      .split(",")
      .map((n) => Number(n))
      .filter((n) => n > 0);
    const lines = p.lines ?? [];
    const chosen = lines.filter((l) => nos.length === 0 || nos.includes(l.line_no));
    const note = (form.note ?? "").trim();
    if (form.action === "settle") {
      if (!form.outcome) return fieldFailure("resolution_invalid", "outcome", "Выберите итог.");
      if (!note) return fieldFailure("note_required", "note", "Напишите заметку.");
    } else {
      if (!form.channel) return fieldFailure("channel_invalid", "channel", "Выберите канал.");
      if (!(form.counterparty_person ?? "").trim()) {
        return fieldFailure(
          "counterparty_person_required",
          "counterparty_person",
          "Укажите, кто со стороны клиента.",
        );
      }
      if (form.action === "claim" && !note) {
        return fieldFailure("reason_required", "note", "Опишите претензию.");
      }
    }
    const channel = (form.channel ?? "phone") as ProjectDeliveryLineRecord["channel"];
    const source = {
      recorded_by_name: ACTOR,
      channel,
      counterparty_person: (form.counterparty_person ?? "").trim(),
      occurred_on: form.occurred_on || companyToday(),
      evidence_name: form.fileName ?? "",
    };
    const wanted = form.action === "settle" ? "disputed" : "delivered";
    // WAY-ACCEPT-1, снимки: пока окно было открыто, клиент принял поставку в Кабинете
    if (window.localStorage.getItem("rt-pf-mock-accept-stale") !== null) {
      const at = p.fulfillment;
      writeProject({
        ...p,
        lines: lines.map((l) => ({ ...l, status: "accepted" })),
        fulfillment: at
          ? { ...at, status: "ACCEPTED", status_name: "Принято клиентом", accepted_at: now() }
          : at,
      });
      return failure(409, "CONFLICT", "Приёмка по этой поставке уже записана.", "erp", {
        backend_status: 409,
        reason: "delivery_line_already_accepted",
        by: "Азамат Тестов",
        side: "client",
        at: now(),
      });
    }
    const decided = chosen.filter((l) => l.status === wanted);
    if (decided.length === 0 || (nos.length > 0 && decided.length < chosen.length)) {
      const disputed = chosen.some((l) => l.status === "disputed");
      const code = disputed ? "delivery_line_already_disputed" : "delivery_line_already_accepted";
      return conflict(
        form.action === "settle" ? "delivery_line_not_disputed" : code,
        "Решение по этой позиции уже записано.",
      );
    }
    const next: MockLine[] = lines.map((l) => {
      if (!chosen.includes(l) || l.status !== wanted) return l;
      if (form.action === "accept") {
        return {
          ...l,
          status: "accepted",
          record: { ...BLANK_RECORD, ...source, kind: "accepted" },
        };
      }
      if (form.action === "claim") {
        return {
          ...l,
          status: "disputed",
          record: { ...BLANK_RECORD, ...source, kind: "claim", claim: note },
        };
      }
      return {
        ...l,
        status: "accepted",
        record: {
          ...BLANK_RECORD,
          ...(l.record ?? {}),
          resolution: form.outcome ?? "",
          resolution_note: note,
          settled_by_name: ACTOR,
        },
      };
    });
    const allAccepted = next.length > 0 && next.every((l) => l.status === "accepted");
    const f = p.fulfillment;
    const moved =
      allAccepted && f
        ? { ...f, status: "ACCEPTED", status_name: "Принято клиентом", accepted_at: now() }
        : f;
    let updated: ProjectState = { ...p, lines: next, fulfillment: moved };
    const code = { accept: "line_accepted", claim: "line_disputed", settle: "line_settled" }[
      form.action as "accept" | "claim" | "settle"
    ];
    for (const line of decided) {
      updated = logged(
        updated,
        `delivery.${code}`,
        "project",
        "",
        "Решение клиента по поставке",
        note,
        form.action === "settle"
          ? null
          : { channel, counterparty_person: source.counterparty_person },
        line.title,
      );
    }
    writeProject(updated);
    return HttpResponse.json(toCard(updated, ok.writer, ok.marker, ok.approver));
  }),

  http.post("*/eds/projects/:ref/act/accepted", async ({ request }) => {
    const ok = guard("full");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p?.act) return notFound();
    if (p.act.status !== "issued") {
      return conflict("act_sign_not_allowed", "Акт сейчас в другом статусе.");
    }
    const form = await multipartFields(request.clone());
    if (!form.channel) return fieldFailure("channel_invalid", "channel", "Выберите канал.");
    if (!(form.counterparty_person ?? "").trim()) {
      return fieldFailure(
        "counterparty_person_required",
        "counterparty_person",
        "Укажите, кто со стороны клиента.",
      );
    }
    const note = (form.note ?? "").trim();
    if (!note && !form.fileName) {
      return fieldFailure("accept_basis_required", "note", "Напишите заметку или приложите скан.");
    }
    let next = logged(
      {
        ...p,
        act: { ...p.act, status: "signed", signed_at: now(), has_scan: Boolean(form.fileName) },
      },
      "act.marked_accepted",
      "act",
      p.act.number,
      "Акт принят клиентом: записал сотрудник",
      note,
      {
        channel: form.channel as NonNullable<ProjectJournalEntry["on_behalf"]>["channel"],
        counterparty_person: (form.counterparty_person ?? "").trim(),
      },
    );
    if (isDone(next)) {
      next = logged(next, "project.done", "project", "", "Проект выполнен");
    }
    writeProject(next);
    return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
  }),

  // --- доставка клиенту (L0-1) -------------------------------------------------------------------------------

  http.post("*/eds/projects/:ref/delivery", async ({ request }) => {
    const ok = guard("read");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    if (!ok.marker) {
      return failure(403, "FORBIDDEN", "Действие не положено вашей роли.", "erp", {
        backend_status: 403,
        backend_code: "ROLE_NOT_PERMITTED",
        reason: "role_not_permitted",
      });
    }
    const f = p.fulfillment;
    if (!f) {
      return conflict(
        "fulfillment_not_ready",
        "Исполнения по проекту ещё нет: оно появляется после договора.",
      );
    }
    const form = await multipartFields(request.clone());
    const action =
      form.action === "delivered"
        ? "delivered"
        : form.action === "in_transit"
          ? "in_transit"
          : null;
    const onDate = form.on_date ?? "";
    if (!action) return fieldFailure("delivery_action_invalid", "action", "Выберите отметку.");
    if (!/^\d{4}-\d{2}-\d{2}$/.test(onDate)) {
      return fieldFailure("delivery_date_invalid", "on_date", "Укажите дату.");
    }
    if (onDate > companyToday()) {
      return fieldFailure("delivery_date_in_future", "on_date", "Дата не может быть в будущем.");
    }
    // SHIP-NEXT-2, снимки: пока окно было открыто, отметку поставил кто-то другой
    const stale = window.localStorage.getItem("rt-pf-mock-delivery-stale") !== null;
    if (stale || !DELIVERY_FROM[action].includes(f.status ?? "")) {
      return conflict("delivery_transition_not_allowed", "Статус поставки уже изменился.");
    }
    const at = `${onDate}T12:00:00+05:00`;
    const waybill = (form.waybill ?? "").trim();
    const delivered = action === "delivered";
    const lineStatus = delivered ? "delivered" : "in_transit";
    const next = logged(
      {
        ...p,
        fulfillment: {
          ...f,
          status: delivered ? "DELIVERED" : "IN_TRANSIT",
          status_name: delivered ? "Доставлено" : "В пути",
          shipped_at: f.shipped_at ?? at,
          delivered_at: delivered ? at : f.delivered_at,
          tracking_number: f.tracking_number || waybill,
          proof_name: form.fileName ?? f.proof_name,
        },
        lines: (p.lines ?? []).map((line) => ({ ...line, status: lineStatus })),
      },
      `project.delivery_${action}`,
      "project",
      "",
      delivered ? "Доставлено клиенту" : "Отправлено клиенту, в пути",
    );
    writeProject(next);
    return HttpResponse.json(toCard(next, ok.writer, ok.marker, ok.approver));
  }),

  http.get("*/eds/projects/:ref/delivery/proof", ({ request }) => {
    const ok = guard("read");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p?.fulfillment?.proof_name) return notFound();
    return new HttpResponse(new TextEncoder().encode("%PDF-1.4 demo\n"), {
      headers: {
        "Content-Type": "application/octet-stream",
        "Content-Disposition": 'attachment; filename="delivery-proof"',
        "X-Content-Type-Options": "nosniff",
      },
    });
  }),

  // --- ссылка клиента на документ в Кабинете (ДК-3б) -------------------------------------------------------

  // Видит и отзывает тот, кто отправляет документ (в мок-ролях — `eds.projects` полный); остальным список пуст.
  http.get("*/eds/projects/:ref/documents/:kind/:docId/client-links", ({ request, params }) => {
    const ok = guard("read");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    const kind = params["kind"] as MockDocLinkKind;
    const id = Number(params["docId"]);
    if (!p || !ownsDocument(p, kind, id)) return notFound();
    if (!ok.writer)
      return HttpResponse.json({ links: [], can_revoke: false, new_link_possible: false });
    // OUT-D: ссылка счёта получателю без почты не дошла (флаг сценария)
    if (kind === "invoice" && window.localStorage.getItem("rt-pf-mock-link-failed") === "on") {
      // ссылка при отказе бота действует, как на сервере: её можно отозвать
      const failed = readDocLinks(kind, id).map((l) => ({
        ...l,
        recipient_hint: "Мадина Тестова",
        delivery_failure: "no_linked_telegram",
      }));
      return HttpResponse.json({
        links: failed,
        can_revoke: failed.some((l) => l.state === "active"),
        new_link_possible: newLinkPossible(p, kind, id),
      });
    }
    const links = readDocLinks(kind, id);
    return HttpResponse.json({
      links: withResendDue(links),
      can_revoke: links.some((l) => l.state === "active"),
      new_link_possible: newLinkPossible(p, kind, id),
    });
  }),

  http.post("*/eds/projects/:ref/documents/:kind/:docId/revoke-links", ({ request, params }) => {
    const ok = guard("read");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    const kind = params["kind"] as MockDocLinkKind;
    const id = Number(params["docId"]);
    if (!p || !ownsDocument(p, kind, id)) return notFound();
    if (!ok.writer) {
      return failure(403, "FORBIDDEN", "Действие не положено вашей роли.", "erp", {
        backend_status: 403,
      });
    }
    return HttpResponse.json({
      links: withResendDue(revokeDocLinks(kind, id)),
      can_revoke: false,
      new_link_possible: newLinkPossible(p, kind, id),
    });
  }),

  // --- файлы ------------------------------------------------------------------------------------------------

  http.get("*/eds/projects/:ref/files/:kind/:docId", ({ request }) => {
    const ok = guard("read");
    if (ok.error) return ok.error;
    const p = findProject(refOf(request));
    if (!p) return notFound();
    const variant = new URL(request.url).searchParams.get("variant") ?? "pdf";
    const bytes = new TextEncoder().encode("%PDF-1.4 demo\n");
    return new HttpResponse(bytes, {
      headers: {
        "Content-Type": variant === "scan" ? "application/octet-stream" : "application/pdf",
        "Content-Disposition": `attachment; filename="${variant === "scan" ? "scan.pdf" : "document.pdf"}"`,
        "X-Content-Type-Options": "nosniff",
      },
    });
  }),
];
