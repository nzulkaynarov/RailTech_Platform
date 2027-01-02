import { HttpResponse, http } from "msw";

import { allows } from "../app/rbac.generated";
import type {
  ImportCounts,
  ImportDetail,
  ImportLink,
  ImportRow,
  ImportSource,
  ImportState,
  PersonRef,
} from "../shared/api/generated/model";
import sampleUrl from "./fixtures/contract-sample.pdf?url";
import { personOf } from "./edsInstructions";
import { buildMe, readSession, sessionRoles } from "./mockSession";

/**
 * Моки реестра импортов (ИМП-1г; BFF `/eds/imports…`). Правила — как у EDS: читающие входящие видят все импорты, остальные
 * (держатели «Импорта» без чтения) — только свои; загрузить и отменить свой импорт может держатель возможности «Импорт»;
 * отмена закрыта, когда по импорту уже создано или он закрыт; тот же файл от того же источника — подсказка о прежнем
 * импорте. Хранится в `localStorage`, как сессия мока. Файлы, партнёры и сотрудники вымышленные.
 */
const KEY = "rt-pf-mock-imports";
const MINUTE = 60_000;

interface Stored {
  id: string;
  number: string;
  fileName: string | null;
  size: number;
  typeCode: string | null;
  state: ImportState;
  unreadReason: string | null;
  source: ImportSource;
  sourceRef: string | null;
  /** `me` — импорт самого сотрудника, кто бы ни вошёл; `null` — партнёр из Кабинета */
  authorId: string | null;
  /** Демо-запись архива: «своя» только у тех, кто работает с архивом; у снабженца и инженера свои — лишь заведённые в сессии */
  seeded?: true;
  /** Только по прямой ссылке (окно проверки справочника): в списки, счётчики и нумерацию не входит */
  hidden?: true;
  createdAt: string;
  links: ImportLink[];
}

/** Загрузка справочника: окно проверки (мок ERP) получает черновик из файла; хук ставит `erpImportReview`. */
type DictionaryUploadHook = (
  item: { id: string; number: string; fileName: string },
  text: string,
) => void;
let dictionaryUploadHook: DictionaryUploadHook | null = null;
export function setDictionaryUploadHook(hook: DictionaryUploadHook): void {
  dictionaryUploadHook = hook;
}

const ago = (minutes: number) => new Date(Date.now() - minutes * MINUTE).toISOString();

function seed(): Stored[] {
  const year = new Date().getFullYear();
  const n = (value: number) => `IMP-${String(year)}-${String(value).padStart(4, "0")}`;
  const row = (over: Partial<Stored> & Pick<Stored, "id" | "number" | "createdAt">): Stored => ({
    fileName: null,
    size: 48_000,
    typeCode: null,
    state: "parsing",
    unreadReason: null,
    source: "platform",
    sourceRef: null,
    authorId: "me",
    seeded: true,
    links: [],
    ...over,
  });
  return [
    row({
      id: "c0000000-0000-4000-8000-000000000144",
      number: n(144),
      fileName: "КП Демо-насосы 28.11.pdf",
      typeCode: "supplier_quote",
      state: "awaiting_review",
      createdAt: ago(2),
    }),
    row({
      id: "c0000000-0000-4000-8000-000000000160",
      number: n(100),
      hidden: true,
      fileName: "countries.xlsx",
      typeCode: "dictionary",
      state: "awaiting_review",
      createdAt: ago(3),
    }),
    // подсказка точки входа не подтвердилась чтением: тип не назван (IMPORT-TRUE-1); в списке не виден
    row({
      id: "c0000000-0000-4000-8000-000000000170",
      number: n(101),
      hidden: true,
      fileName: "Письмо о переезде офиса.pdf",
      state: "awaiting_review",
      createdAt: ago(4),
    }),
    row({
      id: "c0000000-0000-4000-8000-000000000143",
      number: n(143),
      fileName: "Прайс насосы и арматура, декабрь.xlsx",
      typeCode: "price_list",
      state: "parsing",
      createdAt: ago(5),
    }),
    row({
      id: "c0000000-0000-4000-8000-000000000141",
      number: n(141),
      fileName: "Заявка кабель и муфты.docx",
      typeCode: "request",
      state: "done",
      source: "platform",
      authorId: "u-demo-accountant",
      createdAt: ago(60 * 5),
      links: [
        {
          domain: "erp",
          record_type: "request",
          record_id: "21",
          count: 1,
          label: "ЗВ-2026-021",
          parent_ref: "ЗВ-2026-021",
        },
      ],
    }),
    row({
      id: "c0000000-0000-4000-8000-000000000138",
      number: n(138),
      fileName: "Прайс-лист декабрь.xlsx",
      typeCode: "price_list",
      state: "awaiting_decision",
      source: "cabinet",
      sourceRef: "ООО «Демо-Сервис»",
      authorId: null,
      createdAt: ago(60 * 30),
    }),
    row({
      id: "c0000000-0000-4000-8000-000000000131",
      number: n(131),
      fileName: "КП Демо-насосы 14.11.pdf",
      typeCode: "supplier_quote",
      state: "done",
      createdAt: ago(60 * 24 * 17),
      links: [
        {
          domain: "erp",
          record_type: "catalog_item",
          record_id: "73",
          count: 9,
          label: "Задвижка клиновая DN100 PN16, сталь",
        },
      ],
    }),
    row({
      id: "c0000000-0000-4000-8000-000000000140",
      number: n(140),
      fileName: "Спецификация насосной станции.pdf",
      typeCode: "price_list",
      state: "unreadable",
      unreadReason: "read_failed",
      createdAt: ago(60 * 20),
    }),
    row({
      id: "c0000000-0000-4000-8000-000000000142",
      number: n(142),
      fileName: "Тестовый файл.xlsx",
      state: "unreadable",
      unreadReason: "type_unknown",
      createdAt: ago(60 * 3),
    }),
    row({
      id: "c0000000-0000-4000-8000-000000000139",
      number: n(139),
      fileName: "Старый прайс.xlsx",
      state: "cancelled",
      authorId: "u-demo-accountant",
      createdAt: ago(60 * 26),
    }),
  ];
}

/** e2e: `localStorage[rt-pf-mock-imports-by-colleague] = "<id>,<id>"` — эти импорты заводил коллега (пока архив не записан). */
function byColleague(rows: Stored[]): Stored[] {
  try {
    const ids = (window.localStorage.getItem("rt-pf-mock-imports-by-colleague") ?? "").split(",");
    return rows.map((r) => (ids.includes(r.id) ? { ...r, authorId: "u-demo-accountant" } : r));
  } catch {
    return rows;
  }
}

let memory: Stored[] | null = null;
function read(): Stored[] {
  try {
    const raw = window.localStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as Stored[]) : byColleague(seed());
  } catch {
    // Хранилища нет — копия в памяти или заготовка.
    return memory ?? seed();
  }
}
function write(rows: Stored[]): void {
  memory = rows;
  try {
    window.localStorage.setItem(KEY, JSON.stringify(rows));
  } catch {
    // Остаётся копия в памяти.
  }
}

/**
 * ИМП-1г-2: прежний вход («Загрузить прайс», «Разобрать заявку») регистрирует импорт в реестре — номер и исходный файл. Как
 * в BFF: нет права «Импорт» — `undefined`, поле в ответе не появляется; состояние «Завершён» (как в EDS после чтения: «Ждёт проверки», закрывает его только применение — `applyLegacyImport`).
 * `request` — копия запроса с multipart; `text` — вставленный текст (JSON-вход разбора заявки).
 */
export async function registerLegacyImport(
  request: Request | null,
  ref: "legacy:price" | "legacy:request" | `legacy:request:${string}`,
  text?: string,
  stored?: { name: string; size: number },
): Promise<{ import_id: string; number: string } | undefined> {
  const me = who();
  if (!me?.importer && !me?.author) return undefined;
  const uploaded = request ? (await parseForm(request)).file : null;
  // файл заявки, который BFF сам взял у ERP, приходит как есть (имя и размер)
  const file = uploaded ?? stored ?? null;
  if (!file && !text?.trim()) return undefined;
  // EDS не принимает текстовые файлы (415): строки разобраны, номера импорта нет.
  if (file && /\.(txt|csv|tsv)$/i.test(file.name)) return undefined;
  const rows = read();
  const year = new Date().getFullYear();
  const next = Math.max(...rows.map((r) => Number(r.number.slice(-4)))) + 1;
  const item: Stored = {
    id: crypto.randomUUID(),
    number: `IMP-${String(year)}-${String(next).padStart(4, "0")}`,
    fileName: file ? file.name : null,
    size: file ? file.size : (text ?? "").length,
    typeCode: null,
    state: "awaiting_review",
    unreadReason: null,
    source: "platform",
    sourceRef: ref,
    authorId: "me",
    createdAt: new Date().toISOString(),
    links: [],
  };
  write([item, ...rows]);
  return { import_id: item.id, number: item.number };
}

/**
 * Применение в окне проверки (ERP `…/apply`): EDS принимает событие и записывает ссылки на созданное, импорт — «Завершён».
 * Повтор той же записи ссылок не удваивает.
 */
export function applyReviewedImport(importId: string, links: readonly ImportLink[]): void {
  const rows = read();
  const item = rows.find((r) => r.id === importId);
  if (!item) return;
  const known = new Set(item.links.map((l) => `${l.record_type}:${l.record_id}`));
  item.links = [
    ...item.links,
    ...links.filter((l) => !known.has(`${l.record_type}:${l.record_id}`)),
  ];
  item.state = "done";
  write(rows);
}

/** Импорт заводил коллега: «Открыть проверку» автору не принадлежит (для проверки правила «автор или снабжение»). */
export function handOverImport(importId: string): void {
  const rows = read();
  const item = rows.find((r) => r.id === importId);
  if (!item) return;
  item.authorId = "u-demo-accountant";
  write(rows);
}

/** Только e2e: файлы, что ещё «Разбираются», прочитаны — импорт ждёт проверки (в жизни это делает фоновое чтение ERP). */
export function settleParsingImports(): void {
  const rows = read();
  for (const item of rows) {
    if (item.state === "parsing") item.state = "awaiting_review";
  }
  write(rows);
}

/** «Ввести строки вручную» (ERP `…/manual`): EDS принимает `erp.import.parsed` — «Не прочитан» становится «Ждёт проверки». */
export function reopenImportForReview(importId: string, typeCode: string): void {
  const rows = read();
  const item = rows.find((r) => r.id === importId);
  if (!item || item.state !== "unreadable") return;
  item.state = "awaiting_review";
  item.typeCode = typeCode;
  item.unreadReason = null;
  write(rows);
}

/**
 * Отмена в окне проверки (ERP `…/cancel-created`): EDS принимает `erp.import.cancelled` — импорт «Отменён», ссылки
 * «Создано» на удалённые записи ERP убраны. Только открытый или завершённый импорт.
 */
export function cancelReviewedImport(importId: string): void {
  const rows = read();
  const item = rows.find((r) => r.id === importId);
  if (!item || item.state === "cancelled") return;
  item.links = item.links.filter((l) => l.domain !== "erp");
  item.state = "cancelled";
  write(rows);
}

/**
 * ИМП-1б-2: ERP применила принятое (`erp.import.applied`) — как у приёмника EDS: ссылки «Создано» с названиями, подтверждённый тип и
 * «Завершён». Только свой импорт прежнего входа; повтор той же записи ссылок не удваивает.
 */
export function applyLegacyImport(
  importId: string | null | undefined,
  typeCode: string,
  links: readonly ImportLink[],
): void {
  if (!importId) return;
  const me = who();
  const rows = read();
  const item = rows.find((r) => r.id === importId);
  if (!me || !item || !item.sourceRef?.startsWith("legacy:") || !isMine(item, me)) return;
  const known = new Set(item.links.map((l) => `${l.record_type}:${l.record_id}`));
  item.links = [
    ...item.links,
    ...links.filter((l) => !known.has(`${l.record_type}:${l.record_id}`)),
  ];
  item.typeCode = typeCode;
  item.state = "done";
  write(rows);
}

export function resetImports(): void {
  memory = null;
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    // Нечего очищать.
  }
}

function who() {
  const session = readSession();
  if (!session) return null;
  const me = buildMe(session);
  const user = sessionRoles(session)?.user;
  if (!me || !user) return null;
  // справочник файлом — тот, кто правит справочники вручную (зеркало BFF `import_types`)
  const settings =
    allows(me.resources, "company.settings", "full") || allows(me.resources, "admin", "full");
  return {
    id: user.id,
    sees: allows(me.resources, "eds.inbox", "read"),
    importer: allows(me.resources, "eds.inbox.register", "full"),
    // IMP-OWN: загружающий прайс или разбирающий заявку видит свои импорты и без прав на архив (как в BFF).
    author:
      allows(me.resources, "erp.stock", "full") ||
      allows(me.resources, "erp.calc", "full") ||
      settings,
    // Типы «по разделу» (зеркало BFF `import_types`): прайс — снабжение, заявка — расчёт
    types: [
      ...(allows(me.resources, "erp.stock", "full") ? ["price_list"] : []),
      ...(allows(me.resources, "erp.calc", "full") ? ["request"] : []),
      ...(settings ? ["dictionary"] : []),
    ],
    // Зеркало ERP `_gate` для окна проверки: чужой импорт — читающему снабжение или расчёт, прайс — ещё и цены поставщиков
    reviewer:
      allows(me.resources, "erp.stock", "read") ||
      allows(me.resources, "erp.calc", "read") ||
      settings,
    prices: allows(me.resources, "erp.stock", "read"),
  };
}

/** Типы, которые ERP разрешит назвать этому сотруднику (окно проверки); `null` — сессии нет. */
export function settableTypes(): string[] | null {
  return who()?.types ?? null;
}

const failure = (
  status: number,
  code: string,
  message: string,
  details?: Record<string, unknown>,
) =>
  HttpResponse.json({ code, message, source: "eds", ...(details ? { details } : {}) }, { status });
const expired = () => failure(401, "SESSION_EXPIRED", "Сессия истекла");
const forbidden = () =>
  HttpResponse.json(
    {
      code: "FORBIDDEN",
      message: "Раздел или действие не положены вашей роли.",
      source: "bff",
      details: { resource: "eds.inbox", need: "read" },
    },
    { status: 403 },
  );

function authorOf(item: Stored, meId: string): PersonRef | null {
  const id = item.authorId === "me" ? meId : item.authorId;
  return id ? (personOf(id) ?? { id, name: `Сотрудник ${id}`, initials: "СТ" }) : null;
}

function present(item: Stored, meId: string): ImportRow {
  const author = authorOf(item, meId);
  return {
    id: item.id,
    number: item.number,
    file: item.fileName
      ? {
          id: `f${item.id.slice(1)}`,
          name: item.fileName,
          content_type: "application/octet-stream",
          size: item.size,
          uploaded_at: item.createdAt,
        }
      : null,
    // как в BFF: у прежнего входа тип известен по ключу источника
    type_code:
      item.typeCode ??
      (item.sourceRef?.startsWith("legacy:request")
        ? "request"
        : item.sourceRef === "legacy:price"
          ? "price_list"
          : null),
    type_confirmed: item.state === "done",
    state: item.state,
    unread_reason: item.unreadReason,
    source: item.source,
    source_ref: item.sourceRef,
    author,
    mine: author?.id === meId,
    created_at: item.createdAt,
    updated_at: item.createdAt,
    links: item.links,
  };
}

/** WAY-OUT-3: ERP отказывает и автору («Заявка клиента» без права создать заявку) и называет, кто разбирает (e2e). */
export function clerkReviewer(): string | null {
  return typeof sessionStorage === "undefined"
    ? null
    : sessionStorage.getItem("rt.mock.import-reviewers");
}

function detail(item: Stored, meId: string, importer: boolean, duplicate?: Stored): ImportDetail {
  const row = present(item, meId);
  const me = who();
  const reviewable = item.state === "awaiting_review" || item.state === "done";
  return {
    ...row,
    parts: [],
    can_review: reviewable
      ? clerkReviewer() === null &&
        (row.mine || Boolean(me?.reviewer && (item.typeCode !== "price_list" || me.prices)))
      : null,
    review_who_can: reviewable && clerkReviewer() ? [{ name: clerkReviewer() ?? "" }] : null,
    can_reread:
      importer &&
      row.mine &&
      item.links.length === 0 &&
      !(item.sourceRef ?? "").startsWith("legacy:") &&
      (item.state === "awaiting_review" ||
        item.state === "unreadable" ||
        (item.state === "parsing" && Date.now() - Date.parse(item.createdAt) > 10 * 60_000)),
    can_cancel:
      importer &&
      row.mine &&
      item.state !== "done" &&
      item.state !== "cancelled" &&
      item.links.length === 0,
    ...(duplicate ? { duplicate_of: { id: duplicate.id, number: duplicate.number } } : {}),
    ...((item.sourceRef ?? "").startsWith("legacy:request:")
      ? { request_number: (item.sourceRef ?? "").slice("legacy:request:".length) }
      : {}),
  };
}

/** Видимость EDS: читающие входящие видят всё, остальные — только свои. */
function visible(
  rows: Stored[],
  me: NonNullable<ReturnType<typeof who>>,
  withHidden = false,
): Stored[] {
  const shown = withHidden ? rows : rows.filter((item) => !item.hidden);
  return me.sees ? shown : shown.filter((item) => isMine(item, me));
}

function isMine(item: Stored, me: NonNullable<ReturnType<typeof who>>): boolean {
  return item.authorId === "me" && (!item.seeded || me.sees || me.importer);
}

const WAITING: ImportState[] = ["awaiting_review", "awaiting_decision"];

function ofView(item: Stored, view: string, me: NonNullable<ReturnType<typeof who>>): boolean {
  if (view === "waiting") return WAITING.includes(item.state);
  if (view === "mine") return isMine(item, me);
  if (view === "mine_waiting") return WAITING.includes(item.state) && isMine(item, me);
  if (view === "partners") return item.source === "cabinet";
  if (view === "unread") return item.state === "unreadable";
  return true;
}

/**
 * Поля и файл формы multipart без `request.formData()`: в jsdom (vitest) разбор форм в Node не знает чужой `File`
 * (как у моков документов и КП); мок работает и там, и в браузере.
 */
async function parseForm(request: Request): Promise<{
  fields: Record<string, string>;
  file: { name: string; size: number; content: string } | null;
}> {
  const boundary = /boundary=([^;]+)/.exec(request.headers.get("content-type") ?? "")?.[1];
  const fields: Record<string, string> = {};
  let file: { name: string; size: number; content: string } | null = null;
  if (!boundary) return { fields, file };
  const text = new TextDecoder().decode(await request.arrayBuffer());
  for (const part of text.split(`--${boundary}`)) {
    const split = part.indexOf("\r\n\r\n");
    if (split < 0) continue;
    const head = part.slice(0, split);
    const name = /name="([^"]*)"/.exec(head)?.[1];
    if (!name) continue;
    const body = part.slice(split + 4).replace(/\r\n$/, "");
    const filename = /filename="([^"]*)"/.exec(head)?.[1];
    if (filename !== undefined)
      file = { name: filename, size: new TextEncoder().encode(body).length, content: body };
    else fields[name] = body;
  }
  return { fields, file };
}

export const edsImportsHandlers = [
  http.get("*/eds/imports/types", () => {
    const me = who();
    if (!me) return expired();
    if (!me.importer && me.types.length === 0) return forbidden();
    return HttpResponse.json({
      any: me.importer,
      // общее окно называет только то, что само обрабатывает: справочник — со своей страницы
      types: me.importer ? ["price_list", "request"] : me.types.filter((t) => t !== "dictionary"),
      formats: ["pdf", "docx", "xlsx", "xls", "jpg", "png", "webp", "gif"],
    });
  }),

  http.get("*/eds/imports/counts", () => {
    const me = who();
    if (!me) return expired();
    if (!me.sees && !me.importer && !me.author) return forbidden();
    const rows = visible(read(), me);
    const counts: ImportCounts = {
      all: rows.length,
      waiting: rows.filter((r) => ofView(r, "waiting", me)).length,
      mine: rows.filter((r) => ofView(r, "mine", me)).length,
      mine_waiting: rows.filter((r) => ofView(r, "mine_waiting", me)).length,
      partners: rows.filter((r) => ofView(r, "partners", me)).length,
      unread: rows.filter((r) => ofView(r, "unread", me)).length,
    };
    return HttpResponse.json(counts);
  }),

  http.get("*/eds/imports", ({ request }) => {
    const me = who();
    if (!me) return expired();
    if (!me.sees && !me.importer && !me.author) return forbidden();
    const url = new URL(request.url);
    const q = (url.searchParams.get("q") ?? "").toLocaleLowerCase();
    const type = url.searchParams.get("type");
    const source = url.searchParams.get("source");
    const since = url.searchParams.get("since");
    const until = url.searchParams.get("until");
    const view = url.searchParams.get("view") ?? "all";
    const limit = Number(url.searchParams.get("limit") ?? 50);
    const start = Number(url.searchParams.get("cursor") ?? 0);
    const found = visible(read(), me)
      .filter((item) => ofView(item, view, me))
      .filter((item) => !type || item.typeCode === type)
      .filter((item) => !source || item.source === source)
      .filter((item) => !since || item.createdAt.slice(0, 10) >= since)
      .filter((item) => !until || item.createdAt.slice(0, 10) <= until)
      .filter(
        (item) =>
          !q ||
          item.number.toLocaleLowerCase().includes(q) ||
          (item.fileName ?? "").toLocaleLowerCase().includes(q) ||
          (item.typeCode ?? "").includes(q),
      )
      .sort((a, b) => b.createdAt.localeCompare(a.createdAt));
    const items = found.slice(start, start + limit).map((item) => present(item, me.id));
    return HttpResponse.json({
      items,
      next_cursor: start + limit < found.length ? String(start + limit) : null,
    });
  }),

  http.post("*/eds/imports", async ({ request }) => {
    const me = who();
    if (!me) return expired();
    const asked = new URL(request.url).searchParams.get("type");
    if (!me.importer && !(asked && me.types.includes(asked))) return forbidden();
    const { fields, file } = await parseForm(request);
    const text = fields["text"];
    if ((file !== null) === (text !== undefined)) {
      return failure(422, "VALIDATION_FAILED", "Нужен файл или текст — одно из двух.", {
        fields: ["file"],
        reason: "file_or_text",
      });
    }
    if (file && /\.(exe|bat|dll)$/i.test(file.name)) {
      return failure(415, "UNSUPPORTED_MEDIA_TYPE", "Такой файл не принимается.");
    }
    const rows = read();
    const name = file ? file.name : null;
    const size = file ? file.size : (text ?? "").length;
    const same = name
      ? rows.find(
          (item) => item.fileName === name && item.size === size && item.source === "platform",
        )
      : undefined;
    const year = new Date().getFullYear();
    const next = Math.max(...rows.map((r) => Number(r.number.slice(-4)))) + 1;
    const item: Stored = {
      id: crypto.randomUUID(),
      number: `IMP-${String(year)}-${String(next).padStart(4, "0")}`,
      fileName: name,
      size,
      typeCode: asked,
      state: asked === "dictionary" && file ? "awaiting_review" : "parsing",
      unreadReason: null,
      source: "platform",
      sourceRef: !me.importer && asked ? `section:${asked}` : null,
      authorId: "me",
      createdAt: new Date().toISOString(),
      links: [],
    };
    write([item, ...rows]);
    if (asked === "dictionary" && file && dictionaryUploadHook) {
      dictionaryUploadHook({ id: item.id, number: item.number, fileName: file.name }, file.content);
    }
    return HttpResponse.json(detail(item, me.id, me.importer, same), { status: 201 });
  }),

  http.get("*/eds/imports/:id/source", async ({ params }) => {
    const me = who();
    if (!me) return expired();
    const item = visible(read(), me, true).find((r) => r.id === params["id"]);
    if (!item) return failure(404, "NOT_FOUND", "Импорт не найден.");
    if (item.fileName?.toLowerCase().endsWith(".pdf")) {
      // PDF отдаёт образец: окно проверки показывает оригинал рядом
      let pdf: ArrayBuffer;
      try {
        pdf = await (await fetch(sampleUrl)).arrayBuffer();
      } catch {
        pdf = new TextEncoder().encode("%PDF-1.7\n%%EOF\n").buffer;
      }
      return new HttpResponse(pdf, {
        headers: {
          "content-type": "application/pdf",
          "content-disposition": `attachment; filename*=UTF-8''${encodeURIComponent(item.fileName)}`,
        },
      });
    }
    return new HttpResponse("source-bytes-demo", {
      headers: {
        "content-type": "application/octet-stream",
        "content-disposition": `attachment; filename*=UTF-8''${encodeURIComponent(item.fileName ?? "text.txt")}`,
      },
    });
  }),

  http.post("*/eds/imports/:id/cancel", ({ params }) => {
    const me = who();
    if (!me) return expired();
    if (!me.importer) return forbidden();
    const rows = read();
    const item = visible(rows, me).find((r) => r.id === params["id"]);
    if (!item) return failure(404, "NOT_FOUND", "Импорт не найден.");
    if (item.authorId !== "me") {
      return failure(403, "FORBIDDEN", "Отменить может только автор импорта.", {
        reason: "not_author",
      });
    }
    if (item.state === "done" || item.state === "cancelled") {
      return failure(409, "CONFLICT", "Импорт уже закрыт.", { reason: "invalid_state" });
    }
    if (item.links.length > 0) {
      return failure(409, "CONFLICT", "По импорту уже создано — отмена закрыта.", {
        reason: "import_in_use",
      });
    }
    const saved: Stored = { ...item, state: "cancelled" };
    write(rows.map((r) => (r.id === saved.id ? saved : r)));
    return HttpResponse.json(detail(saved, me.id, me.importer));
  }),

  // Читает ERP; мок отвечает сразу итогом: с выбранным типом — «Ждёт проверки», без выбора — «Не прочитан» с той же причиной.
  http.post("*/eds/imports/:id/reread", async ({ params, request }) => {
    const me = who();
    if (!me) return expired();
    if (!me.importer) return forbidden();
    const rows = read();
    const item = visible(rows, me).find((r) => r.id === params["id"]);
    if (!item) return failure(404, "NOT_FOUND", "Импорт не найден.");
    if (item.authorId !== "me") {
      return failure(403, "FORBIDDEN", "Читать заново может только автор импорта.", {
        reason: "not_author",
      });
    }
    if (!detail(item, me.id, me.importer).can_reread) {
      return failure(409, "CONFLICT", "Этот импорт заново не читается.", {
        reason: "invalid_state",
      });
    }
    const body = (await request.json()) as { type_code?: string };
    const typeCode = body.type_code ?? item.typeCode;
    const saved: Stored = typeCode
      ? { ...item, typeCode, state: "awaiting_review", unreadReason: null }
      : { ...item, state: "unreadable", unreadReason: item.unreadReason ?? "type_unknown" };
    write(rows.map((r) => (r.id === saved.id ? saved : r)));
    return HttpResponse.json(detail(saved, me.id, me.importer));
  }),

  http.get("*/eds/imports/:id", ({ params }) => {
    const me = who();
    if (!me) return expired();
    if (!me.sees && !me.importer && !me.author) return forbidden();
    // скрытая в списке заготовка (справочник, неподтверждённый тип) по своему адресу открывается
    const item = visible(read(), me, true).find((r) => r.id === params["id"]);
    if (!item) return failure(404, "NOT_FOUND", "Импорт не найден.");
    return HttpResponse.json(detail(item, me.id, me.importer));
  }),
];
