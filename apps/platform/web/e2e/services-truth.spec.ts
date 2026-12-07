import { type Locator, type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SERVICES-TRUTH: карточка ERP подписывает сбой справочника его названием (связь с расчётами при этом жива), «Состояние
// системы» не говорит «сервер не ответил», когда ответил, а чужая записка по прямой ссылке не врёт «такого документа
// нет». Снимки 1440 и 390 и axe для PR (`E2E_SCREENSHOT_DIR=docs/screens/services-truth`).
const WIDTHS = [1440, 390] as const;
const KEY = "rt-pf-mock-integrations";

/** Мок-стенд: ERP сообщила, что её загрузка справочника ТН ВЭД не работает, а связь и очереди обмена в порядке. */
async function seedBrokenDictionary(page: Page): Promise<void> {
  await page.evaluate(`(() => {
    const key = ${JSON.stringify(KEY)};
    const raw = window.localStorage.getItem(key);
    if (!raw) return;
    const state = JSON.parse(raw);
    const base = state.services.find((s) => s.key === "erp_sync");
    if (!base) return;
    state.services.push({
      ...base,
      key: "erp.customs_tariff",
      title: "Справочник ТН ВЭД",
      status: "fail",
      state: "broken",
      fix_path: "/integrations?tab=erp",
    });
    window.localStorage.setItem(key, JSON.stringify(state));
  })()`);
  await page.reload();
}

type ComponentSeed = { key: string; title: string; status: string; reason: string };

/** Мок-стенд: ответ «Состояния системы» целиком задан сценарием (по одному компоненту на ключ). */
async function seedComponents(page: Page, components: ComponentSeed[]): Promise<void> {
  await page.evaluate(`(() => {
    const key = ${JSON.stringify(KEY)};
    const raw = window.localStorage.getItem(key);
    if (!raw) return;
    const state = JSON.parse(raw);
    state.components = ${JSON.stringify(components)}.map((c) => ({
      ...c,
      checked_at: c.status === "unknown" ? null : "2026-10-26T09:00:00Z",
      expected_on_stand: false,
    }));
    window.localStorage.setItem(key, JSON.stringify(state));
  })()`);
  await page.reload();
}

async function touchState(page: Page): Promise<void> {
  await loginAndWait(page, "admin@demo.example");
  await spaGoto(page, "/admin/integrations");
  const mail = page.locator('article[data-card="mail"]');
  await mail.getByRole("button", { name: "Проверить: Почта" }).click();
  await expect(mail.getByText("Проверено: Работает")).toBeVisible();
}

const OK = { status: "ok", reason: "Отвечает" };

async function shot(page: Page, name: string, scrollTo?: Locator): Promise<void> {
  await page.mouse.move(0, 0);
  await page.evaluate("document.getElementById('main-content')?.scrollTo(0, 0)");
  await scrollTo?.scrollIntoViewIfNeeded();
  await settledScreenshot(page, name);
}

test.describe("SERVICES-TRUTH", () => {
  test("ERP: сбой справочника подписан справочником, «Состояние системы» отвечает", async ({
    page,
  }) => {
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/integrations");
    // Первое же действие записывает состояние мок-стенда в хранилище страницы: после него его можно подправить
    const mail = page.locator('article[data-card="mail"]');
    await mail.getByRole("button", { name: "Проверить: Почта" }).click();
    await expect(mail.getByText("Проверено: Работает")).toBeVisible();
    await seedBrokenDictionary(page);

    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await spaGoto(page, "/admin/integrations");
      const erp = page.locator('article[data-card="erp"]');
      await expect(erp).toContainText("Сбой");
      await expect(erp).toContainText("Справочник ТН ВЭД");
      await expect(erp).not.toContainText("связь с расчётами");
      const system = page.locator('article[data-card="system"]');
      await expect(system).toBeVisible();
      await expect(page.getByText(/сервер не ответил/)).toHaveCount(0);
      await shot(page, "services");
      await expectNoViolations(page, `Сервисы, ${String(width)}`);
    }
  });

  test("«Состояние системы»: CRM ответила, но компонент промолчал — не зелёное, строка с названием", async ({
    page,
  }) => {
    await touchState(page);
    await seedComponents(page, [
      { key: "database", title: "База данных CRM", ...OK },
      { key: "bot", title: "Telegram-бот", ...OK },
      {
        key: "ai_budget",
        title: "Бюджет ИИ сегодня",
        status: "unknown",
        reason: "Журнал расходов шлюза моделей недоступен — расход по системам неизвестен",
      },
    ]);

    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await spaGoto(page, "/admin/integrations");
      const system = page.locator('article[data-card="system"]');
      await expect(system).toContainText("Не удалось проверить");
      await expect(system).not.toContainText("Работает");
      await expect(system).toContainText("Требуют внимания: 1");
      await expect(page.getByText("Бюджет ИИ сегодня").first()).toBeVisible();
      await expect(page.getByText(/сервер не ответил/)).toHaveCount(0);
      await shot(page, "system-silent-component", system);
      await expectNoViolations(page, `Система, молчит компонент, ${String(width)}`);
    }
  });

  test("«Состояние системы»: не проверен ни один компонент — «Не удалось проверить», каждый назван", async ({
    page,
  }) => {
    await touchState(page);
    const silent = (key: string, title: string): ComponentSeed => ({
      key,
      title,
      status: "unknown",
      reason: `Не проверено: ${title} не ответил в срок — обновите карточку через минуту`,
    });
    await seedComponents(page, [
      silent("database", "База данных CRM"),
      silent("queue", "Очередь задач"),
    ]);

    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await spaGoto(page, "/admin/integrations");
      const system = page.locator('article[data-card="system"]');
      await expect(system).toContainText("Не удалось проверить");
      await expect(system).not.toContainText("Работает");
      await expect(system).toContainText("Требуют внимания: 2");
      await shot(page, "system-nothing-checked", system);
      await expectNoViolations(page, `Система, ничего не проверено, ${String(width)}`);
    }
  });

  test("чужая записка по прямой ссылке: «нет или не открыт вам»", async ({ page }) => {
    await loginAndWait(page, "director@demo.example");
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await spaGoto(page, "/eds/approvals/%D0%A1%D0%97-2099%2F999");
      await expect(page.getByText("Такого документа нет, либо он вам не открыт.")).toBeVisible();
      await expect(page.getByText(/не отправлялся на согласование/)).toHaveCount(0);
      await shot(page, "memo-stranger");
      await expectNoViolations(page, `Записка без доступа, ${String(width)}`);
    }
  });
});
