import { expect, test } from "@playwright/test";

import { loginAndWait } from "./support/app";
import { expectNoViolations } from "./support/axe";

// COPY-TRUE-1 на MSW: экран говорит только то, что на нём правда — пустые виды «Контрагентов», пустая «Почта» без вкладки
// «Новые», названия вместо ключей и кодов («Импорт», «Настройки · ИИ», «История»), отказ без просьбы к себе.
// `E2E_SCREENSHOT_DIR` — снимки.
const dir = process.env["E2E_SCREENSHOT_DIR"];

const AUDIT = ["project:PRJ-2026-0107", "invoice:41", "contract:7"].map((id, index) => ({
  id: `copy-${String(index)}`,
  at: new Date().toISOString(),
  actor_type: "user",
  actor_name: "Демо Админов",
  action: "mail_signature.choose",
  entity_type: "outgoing_document",
  entity_id: id,
}));

const IMPORTS = ["dictionary", "price_list", "request", "brand_new_type"].map((code, index) => ({
  id: `c0000000-0000-4000-8000-00000000090${String(index)}`,
  number: `IMP-2026-090${String(index)}`,
  fileName: "demo.xlsx",
  size: 10,
  typeCode: code,
  state: "done",
  unreadReason: null,
  source: "platform",
  sourceRef: `section:${code}`,
  authorId: "me",
  createdAt: new Date().toISOString(),
  links: [],
}));

const SCREENS = [
  {
    name: "counterparties-test",
    user: "manager",
    path: "/crm/clients?view=test",
    text: "Тестовых компаний нет",
  },
  {
    name: "counterparties-do-not-work",
    user: "manager",
    path: "/crm/clients?view=do_not_work",
    text: "Отметка ставится в карточке контрагента.",
  },
  {
    name: "mail-own-mine",
    user: "manager",
    path: "/eds/my-mail",
    text: "Здесь будут письма, которые вам передали или адресовали лично.",
  },
  {
    name: "mail-clerk-mine",
    user: "registrar",
    path: "/eds/mail?tab=mine",
    text: "Возьмите письмо на вкладке «Новые»",
  },
  {
    name: "imports-partners",
    user: "registrar",
    path: "/eds/imports?view=partners",
    text: "От партнёров пока ничего не приходило",
  },
  { name: "imports", user: "registrar", path: "/eds/imports", text: "Другой тип" },
  { name: "ai-spend", user: "admin", path: "/admin/ai-spend", text: "Улучшение текста" },
  {
    name: "history",
    user: "admin",
    path: "/admin/audit",
    text: "Документ клиенту: проект PRJ-2026-0107",
  },
  {
    name: "forbidden",
    user: "manager",
    path: "/dashboard/summary",
    text: "У вас нет возможности «Сводка по компании»",
  },
  { name: "help", user: "manager", path: "/help", text: "С чего начать" },
] as const;

for (const width of [1512, 1280, 390]) {
  test.describe(`COPY-TRUE-1 ${String(width)}`, () => {
    for (const screen of SCREENS) {
      test(screen.name, async ({ page }) => {
        await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
        await page.addInitScript(
          ([audit, imports]) => {
            window.localStorage.setItem("rt-pf-mock-audit", audit);
            window.localStorage.setItem("rt-pf-mock-imports", imports);
          },
          [JSON.stringify(AUDIT), JSON.stringify(IMPORTS)],
        );
        await loginAndWait(page, `${screen.user}@demo.example`);
        await page.goto(screen.path);
        // на телефоне список импорта — без колонки «Тип»: ждём номер строки
        const expected = screen.name === "imports" && width === 390 ? "IMP-2026-0903" : screen.text;
        await expect(page.getByText(expected).filter({ visible: true }).first()).toBeVisible();
        await expect(page.getByText("Что ожидается")).toHaveCount(0);
        await expect(page.getByText(/legacy\.section|assist_improve|invoice:41/)).toHaveCount(0);
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth,
        );
        expect(overflow).toBeLessThanOrEqual(0);
        await expectNoViolations(page, `${screen.name} ${String(width)}`);
        await page.getByText(expected).filter({ visible: true }).first().scrollIntoViewIfNeeded();
        if (dir) await page.screenshot({ path: `${dir}/${screen.name}-${String(width)}.png` });
      });
    }
  });
}
