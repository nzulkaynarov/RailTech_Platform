import { HttpResponse, http } from "msw";

import { inScope } from "./testMarks";
import type {
  CounterpartyPersonPick,
  CounterpartyPick,
  CounterpartyPickIn,
  CounterpartyRoleIn,
} from "../shared/api/generated/model";
import { SUPPLIERS } from "./fixtures/stock";

/**
 * Поле выбора компании и человека (ЕД-6) на моках: ERP `parties/organizations/` и `parties/people/`. Поиск по названию
 * и ИНН, точный ИНН первым, роль формы поднимает свои строки; дубль ИНН при создании — 409 с id найденной компании.
 */
const roles = (on: Partial<CounterpartyPick["roles"]>): CounterpartyPick["roles"] => ({
  client: false,
  supplier: false,
  manufacturer: false,
  partner: false,
  organization: false,
  ...on,
});

const COMPANIES: CounterpartyPick[] = [
  {
    id: "7",
    name: "АО «Демо-Путь»",
    inn: "300000777",
    country: "Узбекистан",
    roles: roles({ client: true }),
    crm_client_id: 41,
    email: "office@demo-put.example",
  },
  {
    // Клиент CRM с карточкой в моках лидов (id 3, три контакта): выбор компании с готовыми контактами в мастере заявки
    id: "70",
    name: "ООО Насос-Сервис Демо",
    inn: "300000003",
    country: "Узбекистан",
    roles: roles({ client: true }),
    crm_client_id: 3,
    email: null,
  },
  {
    // Длинное официальное название (93 знака) и контакт с длинным именем: перенос в мастере заявки (WIZ-CONTACT)
    id: "71",
    name: "Общество с ограниченной ответственностью «Объединённая транспортно-логистическая компания Юг»",
    inn: "300000004",
    country: "Узбекистан",
    roles: roles({ client: true }),
    crm_client_id: 7,
    email: null,
  },
  {
    id: "9",
    name: "ООО «Поставщик Север»",
    inn: null,
    country: "Узбекистан",
    roles: roles({ supplier: true, partner: true }),
    crm_client_id: null,
    email: null,
  },
  {
    // Партнёр, которого заказ не принимает (в архиве): отказ «supplier_archived» доходит до экрана словами (СНАБ-1)
    id: "20",
    name: "Northern Industrial Components and Mechanical Equipment — Regional Supply Partner (Central Asia) LLC",
    inn: "300000888",
    country: "Узбекистан",
    roles: roles({ supplier: true, manufacturer: true, partner: true }),
    crm_client_id: null,
    email: null,
  },
  {
    // PARTNER-GUARD: заявка на подключение партнёром рассматривается — мастер заявки предупреждает, приглашения нет
    id: "15",
    name: "Candidate Pump Demo Co",
    inn: "300001515",
    country: "Китай",
    roles: roles({ supplier: true, partner: true }),
    crm_client_id: null,
    email: "liu.wei@candidate.example",
    partner_hint: "application",
  },
  {
    // Партнёр с договорённостью в каталоге (id совпадает с карточкой поставщика): «Передан партнёру» и его история (LEAD-CLOSE-2)
    id: "2",
    name: "АО «Южный Металл»",
    inn: "300000222",
    country: "Россия",
    roles: roles({ supplier: true, partner: true }),
    crm_client_id: null,
    email: null,
  },
  {
    // PARTNER-PICK: тип «Партнёр» в «Контрагентах» (поставщик каталога), но без отношения «партнёр с кабинетом»:
    // окно «Передан партнёру» обязано её находить
    id: "16",
    name: "ООО «Поставщик Запад»",
    inn: "300001616",
    country: "Узбекистан",
    roles: roles({ supplier: true }),
    crm_client_id: null,
    email: null,
  },
  {
    // PARTNER-PICK: кандидат с заявкой на рассмотрении — на вкладке «Партнёры» его нет, только в «Заявках»
    id: "17",
    name: "ООО «Кандидат Север»",
    inn: "300001717",
    country: "Узбекистан",
    roles: roles({ partner: true }),
    crm_client_id: null,
    email: null,
    partner_hint: "application",
  },
  {
    id: "12",
    name: "ГНИ Мирабадского района",
    inn: "200145778",
    country: "Узбекистан",
    roles: roles({ organization: true }),
    crm_client_id: null,
    email: null,
  },
  {
    id: "13",
    name: "Lokotrans GmbH",
    inn: null,
    country: "Германия",
    roles: roles({ manufacturer: true }),
    crm_client_id: null,
    email: "sales@lokotrans.example",
  },
];

/**
 * «Партнёр» на вкладке «Контрагенты → Партнёры» (ERP `partner_company_ids`, ClientsPage `relationOf`): поставщик или
 * изготовитель каталога, который не клиент, либо клиент с ролью «партнёр». Организация-адресат без других ролей («Роль не
 * указана») и кандидат без поставщика не входят. Одно определение на поле «Передан партнёру» и его проверку.
 */
export const isPartnerRow = (row: CounterpartyPick): boolean =>
  row.roles.client ? row.roles.partner : row.roles.supplier || row.roles.manufacturer;

/** Компания без роли: поиск её не показывает, а ИНН у неё занят — «Завести» по этому ИНН отдаёт её в 409 */
const HIDDEN: CounterpartyPick[] = [
  {
    id: "14",
    name: "ООО «Скрытая Компания»",
    inn: "300000999",
    country: "Узбекистан",
    roles: roles({}),
    crm_client_id: null,
    email: null,
  },
];

// поставщики склада (id совпадают с заказами и запросами цены на моках)
COMPANIES.push(
  ...SUPPLIERS.map((s): CounterpartyPick => ({
    id: String(s.id),
    name: s.name,
    inn: s.inn,
    country: "Узбекистан",
    roles: roles({ supplier: true }),
    crm_client_id: null,
    email: s.email,
  })),
);

const PEOPLE: Record<string, CounterpartyPersonPick[]> = {
  // Клиент заявок демо-мира (КП, карточка заявки): REQ-CONTACT выбирает контакт заявки из его людей
  "1003": [
    {
      id: "31",
      name: "Алия Демо",
      position: "Снабжение",
      email: "aliya@demo.example",
      is_primary: false,
    },
    {
      id: "32",
      name: "Игорь Демо",
      position: "Инженер",
      email: "igor@demo.example",
      is_primary: true,
    },
    { id: "33", name: "Мария Тестова", position: "Бухгалтер", email: null, is_primary: false },
  ],
  "7": [
    {
      id: "41",
      name: "Демо Клиентов",
      position: "Главный инженер",
      email: "d.klientov@demo-put.example",
      is_primary: true,
    },
    {
      id: "43",
      name: "Каримова Дилноза",
      position: "Снабжение",
      email: null,
      is_primary: false,
    },
  ],
  "12": [
    {
      id: "51",
      name: "Абдуллаев Б. Т.",
      position: "Начальник отдела",
      email: "abdullaev@gni.example",
      is_primary: true,
    },
  ],
};

/** Открытые заявки партнёра без компании (письмо, сайт, лид): ERP находит их по почте, ИНН или названию (PARTNER-GUARD) */
const OPEN_APPLICATIONS = [
  { email: "liu.wei@candidate.example", inn: "300001515", name: "candidate rail demo co" },
  { email: "partner.letter@candidate.example", inn: "", name: "заявитель по письму демо" },
];

export const counterpartyPickHandlers = [
  http.get("*/people/partner-hint", ({ request }) => {
    const params = new URL(request.url).searchParams;
    const email = (params.get("email") ?? "").trim().toLocaleLowerCase("ru");
    const inn = (params.get("inn") ?? "").trim();
    const name = (params.get("name") ?? "").trim().toLocaleLowerCase("ru");
    const found = OPEN_APPLICATIONS.some(
      (app) =>
        (email !== "" && app.email === email) ||
        (inn !== "" && app.inn === inn) ||
        (name !== "" && app.name === name),
    );
    return HttpResponse.json({ partner_hint: found ? "application" : null });
  }),
  http.get("*/people/counterparties", ({ request }) => {
    const url = new URL(request.url);
    const q = (url.searchParams.get("q") ?? "").trim().toLocaleLowerCase("ru");
    const role = url.searchParams.get("role") as keyof CounterpartyPick["roles"] | null;
    const limit = Number(url.searchParams.get("limit") ?? "10");
    const onlyPartners = role === "partner" && url.searchParams.get("only_role") === "true";
    const found = COMPANIES.filter(
      (row) =>
        inScope(row.id, url.searchParams.get("test")) &&
        (!onlyPartners || isPartnerRow(row)) &&
        (row.name.toLocaleLowerCase("ru").includes(q) || (row.inn ?? "").includes(q)),
    );
    const rank = (row: CounterpartyPick) =>
      (q !== "" && row.inn === q ? 0 : 2) + (role && row.roles[role] ? 0 : 1);
    const items = [...found].sort((a, b) => rank(a) - rank(b)).slice(0, limit);
    return HttpResponse.json({ items });
  }),
  http.post("*/people/counterparties", async ({ request }) => {
    const body = (await request.json()) as CounterpartyPickIn;
    // как в ERP: дубль по ИНН, а без ИНН — по названию без учёта регистра
    const name = body.name.trim().toLocaleLowerCase("ru");
    const all = [...COMPANIES, ...HIDDEN];
    const twin = body.inn
      ? all.find((row) => row.inn === body.inn)
      : all.find((row) => row.name.toLocaleLowerCase("ru") === name);
    if (twin) {
      return HttpResponse.json(
        {
          code: "CONFLICT",
          message: "Такая компания уже есть.",
          source: "erp",
          details: { reason: "company_exists", existing_id: twin.id, existing: twin },
        },
        { status: 409 },
      );
    }
    const created: CounterpartyPick = {
      id: String(9000 + COMPANIES.length),
      name: body.name.trim(),
      inn: body.inn ?? null,
      country: body.country_id ? "Узбекистан" : null,
      roles: roles({ [body.role ?? "organization"]: true }),
      crm_client_id: null,
      email: null,
    };
    COMPANIES.push(created);
    return HttpResponse.json(created, { status: 201 });
  }),
  http.post("*/people/counterparties/:id/roles", async ({ params, request }) => {
    // как в ERP: компания без роли вне границ контрагентов — для `roles` такой карточки нет
    const row = COMPANIES.find((company) => company.id === String(params["id"]));
    if (!row) {
      return HttpResponse.json(
        { code: "NOT_FOUND", message: "Не найдено.", source: "erp" },
        { status: 404 },
      );
    }
    const body = (await request.json()) as CounterpartyRoleIn;
    row.roles = { ...row.roles, [body.role]: body.on };
    return HttpResponse.json(row);
  }),
  http.get("*/people/counterparties/:id/people", ({ params }) => {
    const id = String(params["id"]);
    if (!COMPANIES.some((row) => row.id === id) && !(id in PEOPLE)) {
      return HttpResponse.json(
        { code: "NOT_FOUND", message: "Не найдено.", source: "erp" },
        { status: 404 },
      );
    }
    // Удалённый контакт заявки (`rt.mock.recipient-archived`) в выбор не попадает, как и в ERP
    const archived =
      typeof sessionStorage !== "undefined" &&
      (sessionStorage.getItem("rt.mock.recipient-archived") ?? "") !== "";
    return HttpResponse.json({
      items: (PEOPLE[id] ?? []).filter((row) => !(archived && id === "1003" && row.id === "31")),
    });
  }),
];

/** Компания поля выбора по id — документы и письма на моках берут из неё название и ИНН */
/** Компании без роли для таблицы «Контрагенты» (КОНТР-1): завели письмом или мастером как «организацию». */
export function mockRolelessCompanies(test: string | null, q: string | null): CounterpartyPick[] {
  const needle = (q ?? "").trim().toLocaleLowerCase("ru");
  return COMPANIES.filter(
    (row) =>
      inScope(row.id, test) &&
      !(row.roles.client || row.roles.partner || row.roles.supplier || row.roles.manufacturer) &&
      (row.name.toLocaleLowerCase("ru").includes(needle) || (row.inn ?? "").includes(needle)),
  );
}

export function pickedCompanyById(id: string): CounterpartyPick | undefined {
  return [...COMPANIES, ...HIDDEN].find((row) => row.id === id);
}

/** Люди компании поля выбора */
export function pickedPeople(id: string): CounterpartyPersonPick[] {
  return PEOPLE[id] ?? [];
}
