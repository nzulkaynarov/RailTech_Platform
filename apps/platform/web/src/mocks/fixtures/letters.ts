import type {
  LetterCard,
  LetterFile,
  LetterZone,
  ResolutionCandidate,
} from "../../shared/api/generated/model";

/**
 * Вымышленные входящие письма EDS для MSW (D1-3, BFF 0.16.0): те же формы, что вернёт BFF по `platform-bff.yaml`. Названия
 * компаний и имена выдуманы (репозиторий публичный). Состояние живёт в памяти страницы: решение директора меняет письмо, и
 * следующий запрос списка и карточки его видит; `resetLetters()` возвращает исходное (тесты).
 */
export const ERP_DOWN_DEAL_NUMBER = "ЗВ-2026-107";

const FILE: LetterFile = {
  id: "30000000-0000-4000-8000-000000000001",
  name: "запрос-на-кп.pdf",
  content_type: "application/pdf",
  size: 184_320,
  uploaded_at: "2026-10-24T09:14:00Z",
};
const SPEC_FILE: LetterFile = {
  id: "30000000-0000-4000-8000-000000000002",
  name: "техзадание.docx",
  content_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  size: 52_480,
  uploaded_at: "2026-10-24T09:14:30Z",
};

const person = (id: string, name: string) => ({
  id,
  name,
  initials: name
    .split(" ")
    .slice(0, 2)
    .map((p) => p[0])
    .join("")
    .toUpperCase(),
});
export const DIRECTOR = person("1", "Демо Директоров");
const MANAGER = person("2", "Демо Менеджеров");
/** Делопроизводитель (P8): регистрирует некоммерческие входящие. */
export const REGISTRAR = person("7", "Демо Канцелярова");

const TAX_FILE: LetterFile = {
  id: "30000000-0000-4000-8000-000000000108",
  name: "требование-гни.pdf",
  content_type: "application/pdf",
  size: 96_256,
  uploaded_at: "2026-10-29T10:02:00Z",
};

/** Требование налоговой из кабинета налогоплательщика (SPEC-v3 §3.2a п. 1): зарегистрировано вручную, ждёт резолюции. */
function taxNotice(): LetterCard {
  return {
    id: "20000000-0000-4000-8000-000000000108",
    number: "ВХ-108/26",
    status: "awaiting_resolution",
    subject: "Требование о представлении пояснений по НДС за III квартал",
    summary: "Пояснить расхождение между декларацией и счетами-фактурами за III квартал.",
    urgent: true,
    received_at: "2026-10-29",
    registered_at: "2026-10-29T10:05:00Z",
    registered_by: REGISTRAR,
    addressee: DIRECTOR,
    manager: null,
    sender: {
      name: "ГНИ Демо-района",
      inn: null,
      contact: null,
      company_id: null,
      contact_id: null,
    },
    sender_ref: { number: "04-12/3456", date: "2026-10-28" },
    client: null,
    request: null,
    stage: "RESOLUTION",
    lost_at_step: null,
    files: [TAX_FILE],
    resolution: null,
    return_comment: null,
    reject_reason: null,
    journal: [
      { at: "2026-10-29T10:05:00Z", action: "letter.registered", by: REGISTRAR, comment: null },
    ],
    sources: { crm: "ok", erp: "ok" },
    kind: "tax_notice",
    receipt_method: "taxpayer_cabinet",
    signed_by: "Начальник инспекции Демо Налогов",
    document_due: "2026-11-05",
    related: null,
  };
}

/**
 * Пара похожих писем одного отправителя с одной темой (ПОХ-1): «Похоже на» у ВХ-98/26 и ВХ-99/26. Длинные название
 * компании (93 знака) и тема — проверка, что блок и окно поиска не ломаются.
 */
const SIMILAR_SENDER =
  "Общество с ограниченной ответственностью «Демонстрационная Промышленно-Транспортная Группа 1»";
const SIMILAR_SUBJECT =
  "Повторный запрос коммерческого предложения на поставку насосного оборудования, запорной арматуры и кабельной продукции для объекта";

function similarPair(): LetterCard[] {
  const base = taxNotice();
  const make = (n: number, day: string, ref: string): LetterCard => ({
    ...base,
    id: `20000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    number: `ВХ-${String(n)}/26`,
    subject: SIMILAR_SUBJECT,
    summary: "Просим ускорить ответ на запрос от 12.11.",
    urgent: false,
    received_at: day,
    registered_at: `${day}T09:10:00Z`,
    sender: { ...base.sender, name: SIMILAR_SENDER },
    sender_ref: { number: ref, date: day },
    // «Возвращено» — письмо открыто (дубль закрывает его без подтверждения), но не попадает в очередь директора и бейджи
    status: "returned",
    return_comment: "Уточните срок ответа и приложите запрос отправителя",
    journal: [
      { at: `${day}T09:10:00Z`, action: "letter.registered", by: REGISTRAR, comment: null },
    ],
  });
  return [make(98, "2026-10-29", "142/СЭ"), make(99, "2026-10-30", "151/СЭ")];
}

/**
 * Письмо банка «Для сведения» (P8b, SPEC-v3 §3.2a п. 2): директор принял к сведению и отметил бухгалтера в «Ознакомить»,
 * бухгалтер ознакомился. Путь делопроизводства — у письма есть вид документа.
 */
function bankNoted(): LetterCard {
  const director = { id: "u-demo-director", name: "Демо Директоров", initials: "ДД" };
  const accountant = { id: "u-demo-accountant", name: "Демо Бухгалтеров", initials: "ДБ" };
  return {
    ...taxNotice(),
    id: "20000000-0000-4000-8000-000000000100",
    number: "ВХ-100/26",
    previous_number: "ВХ-100",
    status: "noted",
    subject: "Изменение тарифов на расчётно-кассовое обслуживание с 1 декабря",
    summary: "Банк сообщает о новых тарифах на платёжные поручения и выписки с 01.12.2026.",
    urgent: false,
    received_at: "2026-10-20",
    registered_at: "2026-10-20T08:40:00Z",
    sender: {
      name: "АКБ «Демо-Банк»",
      inn: "200100200",
      contact: null,
      company_id: null,
      contact_id: null,
    },
    sender_ref: { number: "12-07/881", date: "2026-10-18" },
    files: [],
    kind: "bank",
    receipt_method: "email",
    signed_by: null,
    document_due: null,
    track: "office",
    office_resolution: {
      kind: "info",
      text: "Принять к сведению.",
      due: null,
      responsible: null,
      co_executors: [],
      acquaint: [accountant],
      decided_by: director,
      decided_at: "2026-10-20T10:15:00Z",
    },
    instructions: [],
    acquaintances: [{ person: accountant, acknowledged_at: "2026-10-21T05:30:00Z" }],
    journal: [
      { at: "2026-10-20T08:40:00Z", action: "letter.registered", by: REGISTRAR, comment: null },
      {
        at: "2026-10-20T10:15:00Z",
        action: "letter.resolved",
        by: director,
        comment: "Принять к сведению.",
      },
      {
        at: "2026-10-21T05:30:00Z",
        action: "letter.acknowledged",
        by: accountant,
        comment: null,
      },
    ],
  };
}

interface Seed {
  n: number;
  subject: string;
  summary: string;
  client: string;
  inn: string;
  clientId: string;
  urgent?: boolean;
  files?: LetterFile[];
  /** Файлы клиента к заявке из кабинета (ERP, СЦ-10). */
  requestFiles?: { id: number; name: string; uploaded_at: string }[];
  title: string;
}

const SEEDS: readonly Seed[] = [
  {
    n: 104,
    subject: "Запрос коммерческого предложения на приводы задвижек",
    summary:
      "Просим рассмотреть поставку 12 приводов задвижек ЭП-6 с монтажом до конца квартала.\nНужны сроки поставки, гарантийные условия и стоимость шефмонтажа.",
    client: "ООО «Демо-Трейд»",
    inn: "300123456",
    clientId: "42",
    urgent: true,
    files: [FILE, SPEC_FILE],
    title: "Приводы задвижек",
  },
  {
    n: 105,
    subject: "Цены на профильные скрепления",
    summary: "Нужен расчёт на 4 000 комплектов скреплений для участка трубопровода.",
    client: "АО «Демо-Пром»",
    inn: "300654321",
    clientId: "43",
    files: [FILE],
    title: "Профильные скрепления",
  },
  {
    n: 106,
    subject: "Монтаж и наладка насосных агрегатов",
    summary: "Просим предложить монтаж и наладку насосных агрегатов на двух площадках.",
    client: "ООО «Демо-Сигнал»",
    inn: "300777888",
    clientId: "44",
    requestFiles: [{ id: 9, name: "spec.pdf", uploaded_at: "2026-10-24T08:50:00Z" }],
    title: "Насосные агрегаты",
  },
  {
    n: 107,
    subject: "Поставка кабельной продукции",
    summary: "Нужен кабель сигнально-блокировочный, 6 км, с доставкой.",
    client: "ООО «Демо-Кабель»",
    inn: "300999111",
    clientId: "45",
    title: "Кабель СБ",
  },
];

function awaiting(seed: Seed): LetterCard {
  const number = `ВХ-${String(seed.n)}/26`;
  const dealNumber = `ЗВ-2026-${String(seed.n)}`;
  return {
    id: `20000000-0000-4000-8000-${String(seed.n).padStart(12, "0")}`,
    number,
    status: "awaiting_resolution",
    subject: seed.subject,
    summary: seed.summary,
    urgent: seed.urgent ?? false,
    received_at: "2026-10-24",
    registered_at: "2026-10-24T09:15:00Z",
    registered_by: null,
    addressee: DIRECTOR,
    manager: MANAGER,
    sender: {
      name: seed.client,
      inn: seed.inn,
      contact: "Алия Демо",
      company_id: null,
      contact_id: null,
    },
    sender_ref: { number: `исх-${String(seed.n - 80)}`, date: "2026-10-22" },
    client: {
      id: seed.clientId,
      name: seed.client,
      inn: seed.inn,
      path: `/crm/clients/${seed.clientId}`,
    },
    request: {
      number: dealNumber,
      title: dealNumber === ERP_DOWN_DEAL_NUMBER ? null : seed.title,
      path: `/erp/requests?request=${encodeURIComponent(dealNumber)}&panel=open&tab=task`,
      ...(seed.requestFiles ? { files: seed.requestFiles } : {}),
    },
    stage: "RESOLUTION",
    lost_at_step: null,
    files: seed.files ?? [],
    resolution: null,
    return_comment: null,
    reject_reason: null,
    journal: [
      {
        at: "2026-10-24T09:15:00Z",
        action: "letter.registered",
        by: null,
        comment: null,
      },
    ],
    sources: { crm: "ok", erp: dealNumber === ERP_DOWN_DEAL_NUMBER ? "unavailable" : "ok" },
  };
}

function decided(n: number, patch: Partial<LetterCard>): LetterCard {
  const base = awaiting({
    n,
    subject: "Поставка насосов для ремонта цеха",
    summary: "Нужна поставка насосов Н65, 40 штук.",
    client: "ООО «Демо-Путь»",
    inn: "300555222",
    clientId: "46",
    title: "Насосы",
  });
  return { ...base, ...patch };
}

function seedLetters(): LetterCard[] {
  return [
    ...SEEDS.map(awaiting),
    decided(101, {
      status: "resolved",
      stage: "CALCULATION",
      resolution: {
        text: "Посчитать с запасом по складу, срок поставки — до конца ноября.",
        assignees: [
          { person: person("31", "Демо Снабженцев"), zone: "goods" },
          { person: person("41", "Демо Инженеров"), zone: "services" },
        ],
        due: "2026-10-30",
        min_margin_pct: "15",
        decided_by: DIRECTOR,
        decided_at: "2026-10-26T08:00:00Z",
      },
      journal: [
        { at: "2026-10-24T09:15:00Z", action: "letter.registered", by: null, comment: null },
        {
          at: "2026-10-26T08:00:00Z",
          action: "letter.resolved",
          by: DIRECTOR,
          comment: "Посчитать с запасом по складу, срок поставки — до конца ноября.",
        },
      ],
    }),
    decided(102, {
      status: "returned",
      stage: "REQUEST",
      subject: "Письмо без реквизитов",
      return_comment: "Нет объёма и сроков. Уточните у клиента и подайте заново.",
    }),
    decided(103, {
      status: "rejected",
      stage: "LOST",
      lost_at_step: 2,
      subject: "Предложение сотрудничества от агентства",
      reject_reason: "Не наш профиль.",
    }),
    taxNotice(),
    ...similarPair(),
    bankNoted(),
  ];
}

let letters = seedLetters();

export const readLetters = (): LetterCard[] => letters;
export const writeLetters = (next: LetterCard[]): void => {
  letters = next;
};
export function resetLetters(): void {
  letters = seedLetters();
}

export function findLetter(ref: string): LetterCard | undefined {
  return letters.find((l) => l.id === ref || l.number === ref);
}

/** Кандидаты в исполнители по зонам: в «товарах» двое (нужно выбрать), в остальных по одному (выбирается сам). */
export const CANDIDATES: Record<LetterZone, ResolutionCandidate[]> = {
  goods: [
    { id: "31", name: "Демо Снабженцев", initials: "ДС", position: "Специалист по снабжению" },
    { id: "32", name: "Образец Закупщиков", initials: "ОЗ", position: "Закупщик" },
  ],
  services: [{ id: "41", name: "Демо Инженеров", initials: "ДИ", position: "Главный инженер" }],
  payment_terms: [{ id: "51", name: "Демо Бухгалтеров", initials: "ДБ", position: "Бухгалтер" }],
};
