import { HttpResponse, http } from "msw";

import type { MockRole } from "./fixtures/roles";
import type { QueueCard, UnownedItem, UnownedList } from "../shared/api/generated/model";

/**
 * Моки «Без ответственного» (RESP-3b; BFF `/unowned`, `/unowned/hand-over`, плитка Главной). Два отключённых сотрудника:
 * у одного есть заместитель (предложен), у другого нет. Данные только для показа: передача убирает строку из списка.
 */
const SEED: readonly UnownedItem[] = [
  {
    key: "crm:lead:101",
    system: "crm",
    kind: "lead",
    id: "101",
    title: "Офисная мебель, ООО «Альфа»",
    former: "Рустам Ушедший",
    former_id: "101",
    proposed: { id: "u-demo-manager", name: "Демо Менеджеров" },
    path: "/crm/leads/101",
  },
  {
    key: "crm:lead:102",
    system: "crm",
    kind: "lead",
    id: "102",
    title: "Упаковочная плёнка, ИП Каримов",
    former: "Рустам Ушедший",
    former_id: "101",
    proposed: { id: "u-demo-manager", name: "Демо Менеджеров" },
    path: "/crm/leads/102",
  },
  {
    key: "crm:lead:103",
    system: "crm",
    kind: "lead",
    id: "103",
    title: "Складские стеллажи, ООО «Бета»",
    former: "Рустам Ушедший",
    former_id: "101",
    proposed: { id: "u-demo-manager", name: "Демо Менеджеров" },
    path: "/crm/leads/103",
  },
  {
    key: "erp:request:31",
    system: "erp",
    kind: "request",
    id: "31",
    title: "RQ-2026-31 Паллеты и тара",
    former: "Рустам Ушедший",
    former_id: "101",
    proposed: { id: "u-demo-manager", name: "Демо Менеджеров" },
    path: "/erp/requests/RQ-2026-31",
  },
  {
    key: "erp:request:32",
    system: "erp",
    kind: "request",
    id: "32",
    title: "RQ-2026-32 Метизы и крепёж",
    former: "Рустам Ушедший",
    former_id: "101",
    proposed: { id: "u-demo-manager", name: "Демо Менеджеров" },
    path: "/erp/requests/RQ-2026-32",
  },
  {
    key: "crm:mail:7",
    system: "crm",
    kind: "mail",
    id: "7",
    title: "IN-2026-14 Запрос коммерческого предложения",
    former: "Рустам Ушедший",
    former_id: "101",
    proposed: { id: "u-demo-manager", name: "Демо Менеджеров" },
    path: "/crm/mail/7",
  },
  {
    key: "eds:instruction:a1",
    system: "eds",
    kind: "instruction",
    id: "a1",
    title: "ВХ-14/26 · Ответить заказчику по срокам поставки",
    former: "Лейла Бывшая",
    former_id: "102",
    path: "/eds/letters/a1",
  },
  {
    key: "crm:client:55",
    system: "crm",
    kind: "client",
    id: "55",
    title: "ООО «Гамма»",
    former: "Лейла Бывшая",
    former_id: "102",
    path: "/crm/clients/55",
  },
];

let items: UnownedItem[] = [...SEED];

export function resetUnowned(): void {
  items = [...SEED];
}

const WORDS: Record<string, [string, string, string]> = {
  lead: ["лид", "лида", "лидов"],
  request: ["заявка", "заявки", "заявок"],
  mail: ["письмо", "письма", "писем"],
  instruction: ["поручение", "поручения", "поручений"],
  client: ["клиент", "клиента", "клиентов"],
};

function form(n: number, w: [string, string, string]): string {
  if (n % 10 === 1 && n % 100 !== 11) return w[0];
  if (n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14)) return w[1];
  return w[2];
}

/** Плитка Главной: тем, у кого в «виде» `company.settings: full` (держатели передачи), пока есть что передать. */
export function unownedCards(view: readonly MockRole[]): QueueCard[] {
  if (!view.some((role) => role.access["company.settings"] === "full") || items.length === 0) {
    return [];
  }
  const counts = new Map<string, number>();
  for (const item of items) counts.set(item.kind, (counts.get(item.kind) ?? 0) + 1);
  const hint = [...counts]
    .map(([kind, n]) => `${String(n)} ${form(n, WORDS[kind] ?? ["объект", "объекта", "объектов"])}`)
    .join(" · ");
  return [
    {
      key: "unowned_objects",
      label: "Без ответственного",
      count: items.length,
      hint,
      path: "/dashboard/unowned",
    },
  ];
}

export const unownedHandlers = [
  http.get("*/unowned", () => {
    const body: UnownedList = { items, total: items.length, partial: false };
    return HttpResponse.json(body);
  }),
  http.post("*/unowned/hand-over", async ({ request }) => {
    const body = (await request.json()) as { keys: string[] };
    const before = items.length;
    items = items.filter((item) => !body.keys.includes(item.key));
    return HttpResponse.json({ handed: before - items.length, refused: [] });
  }),
  http.post("*/unowned/close", async ({ request }) => {
    const body = (await request.json()) as { key: string };
    items = items.filter((item) => item.key !== body.key);
    return new HttpResponse(null, { status: 204 });
  }),
];
