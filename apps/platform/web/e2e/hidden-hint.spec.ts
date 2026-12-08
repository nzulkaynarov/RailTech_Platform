import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// HIDDEN-HINT: под пустым списком, из которого уходят тестовые компании, — одна и та же подсказка, пока выключено
// «Показывать тестовые». MSW живёт в service worker — `page.route` его ответы не видит: список делаем пустым, а переключатель —
// нужным подменой fetch страницы. Проекты снимает eds-projects.spec.ts (PROJ-VISIBLE).
const HINT = /Тестовые компании скрыты, их включают в профиле\./;
const RIGHTS = { manage: true, ship: true };

interface List {
  name: string;
  path: string;
  /** Адрес запроса списка (регулярное выражение для fetch страницы) и пустой ответ. */
  url: string;
  body: object;
  title: string;
}

const LISTS: List[] = [
  {
    name: "requests",
    path: "/erp/requests",
    url: "/erp/calc/requests",
    body: { items: [], total: 0, offset: 0, limit: 25 },
    title: "Открытых заявок нет",
  },
  {
    name: "payments",
    path: "/eds/payments",
    url: "/eds/payments(\\\\?|$)",
    body: {
      tab: "awaiting",
      count: 0,
      counts: { to_issue: 0, awaiting: 0, proofs: 0, overdue: 0 },
      memos_to_pay: 0,
      bank_details_ready: true,
      items: [],
      sources: { erp: "ok", eds: "ok" },
    },
    title: "Нет счетов, которые ждут оплаты",
  },
  {
    name: "documents",
    path: "/eds/documents",
    url: "/eds/documents(\\\\?|$)",
    body: { items: [], next_cursor: null },
    title: "В реестре пока пусто",
  },
  {
    name: "inbox",
    path: "/eds/inbox",
    url: "/eds/letters(\\\\?|$)",
    body: { items: [], next_cursor: null },
    title: "Решений от вас пока не требуется",
  },
  {
    name: "leads",
    path: "/crm/leads?view=all",
    url: "/crm/leads(\\\\?|$)",
    body: { items: [], total: 0 },
    title: "Лидов пока нет",
  },
  {
    name: "orders",
    path: "/erp/stock?view=orders",
    url: "/erp/stock/orders(\\\\?|$)",
    body: { items: [], rights: { ...RIGHTS, prices: true } },
    title: "Заказов партнёрам нет",
  },
  {
    name: "receipts",
    path: "/erp/stock?view=receipts",
    url: "/erp/stock/receipts(\\\\?|$)",
    body: { pending: [], done: [], rights: RIGHTS },
    title: "Ничего не ждём",
  },
  {
    name: "shipments",
    path: "/erp/stock?view=shipments",
    url: "/erp/stock/shipments(\\\\?|$)",
    body: { items: [], rights: RIGHTS },
    title: "Отгрузок пока не было",
  },
];

for (const [width, height] of [
  [1440, 900],
  [390, 844],
] as const) {
  for (const list of LISTS) {
    for (const showTest of [false, true]) {
      test(`HIDDEN-HINT: ${list.name}, «Показывать тестовые» = ${String(showTest)} (${String(width)})`, async ({
        page,
      }) => {
        await page.setViewportSize({ width, height });
        await page.addInitScript(`(() => {
          const original = window.fetch.bind(window);
          const json = (body) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
          window.fetch = async (input, init) => {
            const url = input instanceof Request ? input.url : String(input);
            if (new RegExp(${JSON.stringify(list.url)}).test(url)) return json(${JSON.stringify(list.body)});
            const response = await original(input, init);
            if (/\\/me\\/profile(\\?|$)/.test(url) && response.ok) {
              return json({ ...(await response.json()), show_test: ${String(showTest)} });
            }
            return response;
          };
        })()`);
        await loginAndWait(page, "director@demo.example");
        await spaGoto(page, list.path);
        await expect(page.getByText(list.title)).toBeVisible();
        const hint = page.getByText(HINT);
        if (showTest) {
          // профиль уже загружен, когда виден заголовок страницы; подсказки нет и дальше
          await page.waitForTimeout(500);
          await expect(hint).toHaveCount(0);
        } else {
          await expect(hint).toBeVisible();
        }
        await expectNoViolations(
          page,
          `${list.name}, тестовые ${String(showTest)}, ${String(width)}`,
        );
        await shot(page, `hint-${list.name}-${showTest ? "test-on" : "test-off"}`);
      });
    }
  }
}
